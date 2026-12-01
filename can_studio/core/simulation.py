"""A self-contained RoboMaster / DAMIAO motor simulation.

The simulator exists so the studio is fully usable without a USB-CAN adapter:
feedback frames are encoded exactly like the real devices, and transmitted
control frames drive the simulated physics in closed loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import random
import time

from PySide6.QtCore import QTimer

from .bus import CanBackend
from .can_codec import CanFrame, DIR_RX, clamp, float_to_uint
from .protocols import (
    DM_CLEAR_ERROR,
    DM_DISABLE,
    DM_ENABLE,
    DM_SET_ZERO,
    MODEL_INFO,
)

C620_SCALE = MODEL_INFO["m3508"]["current_scale"]


@dataclass
class SimMotor:
    can_id: int
    angle_deg: float = 0.0
    speed: float = 0.0
    current_target: float = 0.0
    current: float = 0.0
    temp: float = 26.0
    enabled: bool = True

    def encode(self) -> bytes:
        angle_raw = int((self.angle_deg % 360.0) / 360.0 * 8192) & 0xFFFF
        speed = int(clamp(round(self.speed), -32768, 32767))
        current_raw = int(clamp(round(self.current / C620_SCALE), -32768, 32767))
        temp = int(clamp(round(self.temp), 0, 255))
        return bytes(
            (
                (angle_raw >> 8) & 0xFF,
                angle_raw & 0xFF,
                (speed >> 8) & 0xFF,
                speed & 0xFF,
                (current_raw >> 8) & 0xFF,
                current_raw & 0xFF,
                temp,
                0,
            )
        )


@dataclass
class SimDmMotor:
    can_id: int
    feedback_id: int
    position: float = 0.0
    velocity: float = 0.0
    torque: float = 0.0
    target_position: float = 0.0
    kp: float = 20.0
    kd: float = 1.0
    enabled: bool = True
    error: int = 0
    t_mos: float = 27.0
    t_rotor: float = 28.0
    limits: dict = field(default_factory=lambda: dict(MODEL_INFO["dm4310"]["mapping"]))

    def step(self, dt: float) -> None:
        if not self.enabled:
            self.velocity *= max(0.0, 1.0 - 6.0 * dt)
            self.position += self.velocity * dt
            self.torque *= max(0.0, 1.0 - 8.0 * dt)
            return
        v_max = self.limits["v_max"]
        desired = clamp(self.kp * (self.target_position - self.position), -v_max, v_max)
        acceleration = (desired - self.velocity) * 12.0
        self.velocity = clamp(self.velocity + acceleration * dt, -v_max, v_max)
        self.position = clamp(self.position + self.velocity * dt, self.limits["p_min"], self.limits["p_max"])
        self.torque = clamp(acceleration * 0.06 + self.velocity * 0.01, self.limits["t_min"], self.limits["t_max"])
        heat = abs(self.torque) * 1.1
        self.t_mos += (heat - (self.t_mos - 27.0) * 0.08) * dt
        self.t_rotor += (heat * 1.6 - (self.t_rotor - 28.0) * 0.06) * dt
        self.t_mos = clamp(self.t_mos, 27.0, 120.0)
        self.t_rotor = clamp(self.t_rotor, 28.0, 140.0)

    def encode(self) -> bytes:
        motor_id = self.can_id & 0x0F
        p = float_to_uint(self.position, self.limits["p_min"], self.limits["p_max"], 16)
        v = float_to_uint(self.velocity, self.limits["v_min"], self.limits["v_max"], 12)
        t = float_to_uint(self.torque, self.limits["t_min"], self.limits["t_max"], 12)
        t_mos = int(clamp(round(self.t_mos), 0, 255))
        t_rotor = int(clamp(round(self.t_rotor), 0, 255))
        return bytes(
            (
                ((motor_id & 0x0F) << 4) | (self.error & 0x0F),
                (p >> 8) & 0xFF,
                p & 0xFF,
                (v >> 4) & 0xFF,
                ((v & 0x0F) << 4) | ((t >> 8) & 0x0F),
                t & 0xFF,
                t_mos,
                t_rotor,
            )
        )


class DemoBackend(CanBackend):
    """50 Hz feedback per motor on a simulated 1 Mbit/s bus."""

    name = "simulator"
    display_name = "内置模拟器"

    def __init__(self, config: dict | None = None) -> None:
        super().__init__(config)
        self.motors: dict[int, SimMotor] = {
            can_id: SimMotor(can_id=can_id, temp=27.0 + can_id * 2.5)
            for can_id in range(1, 5)
        }
        self.dm_motors: dict[int, SimDmMotor] = {
            0x01: SimDmMotor(
                can_id=0x01,
                feedback_id=0x10,
                position=0.7,
                velocity=0.0,
                target_position=0.7,
            )
        }
        self._timer = QTimer(self)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._tick)
        self._accumulated = 0.0
        self._frames = 0
        self._rng = random.Random(3508)

    def open(self) -> bool:
        self._open = True
        self._timer.start()
        self.connection_changed.emit(True, "模拟总线 · 1 Mbit/s · 4×M3508 + DM4310")
        return True

    def close(self) -> None:
        self._timer.stop()
        if self._open:
            self._open = False
            self.connection_changed.emit(False, "模拟总线已停止")

    # -- control -----------------------------------------------------------
    def send(self, frame: CanFrame) -> bool:
        if frame.can_id == 0x200:
            self._apply_dji_group(frame, 0)
        elif frame.can_id == 0x1FF:
            self._apply_dji_group(frame, 0)
        elif frame.can_id == 0x2FF:
            self._apply_dji_group(frame, 4)
        elif frame.can_id in self.dm_motors:
            self._apply_dm(frame)
        # The simulator acknowledges every frame so the UI never reports a
        # spurious send failure for IDs it does not simulate.
        return True

    def _apply_dji_group(self, frame: CanFrame, offset: int) -> None:
        for slot in range(4):
            motor_id = offset + slot + 1
            raw = int.from_bytes(frame.data[slot * 2 : slot * 2 + 2], "big", signed=True)
            motor = self.motors.get(motor_id)
            if motor is None and raw:
                motor = SimMotor(can_id=motor_id)
                self.motors[motor_id] = motor
            if motor is not None:
                motor.current_target = raw * C620_SCALE

    def _apply_dm(self, frame: CanFrame) -> None:
        motor = self.dm_motors[frame.can_id]
        data = frame.data
        if len(data) < 8:
            return
        if data[:7] == b"\xff" * 7:
            command = data[7]
            if command == DM_ENABLE:
                motor.enabled = True
                motor.error = 0
            elif command == DM_DISABLE:
                motor.enabled = False
            elif command == DM_SET_ZERO:
                motor.position = 0.0
                motor.target_position = 0.0
            elif command == DM_CLEAR_ERROR:
                motor.error = 0
            return
        p_raw = (data[0] << 8) | data[1]
        kp_raw = ((data[3] & 0x0F) << 8) | data[4]
        limits = motor.limits
        span_p = limits["p_max"] - limits["p_min"]
        motor.target_position = p_raw / 65535.0 * span_p + limits["p_min"]
        motor.kp = kp_raw / 4095.0 * (limits["kp_max"] - limits["kp_min"]) + limits["kp_min"]
        kd_raw = (data[5] << 4) | (data[6] >> 4)
        motor.kd = kd_raw / 4095.0 * (limits["kd_max"] - limits["kd_min"]) + limits["kd_min"]

    # -- simulation --------------------------------------------------------
    def _tick(self) -> None:
        dt = 0.01
        self._accumulated += dt
        for motor in self.motors.values():
            if motor.enabled:
                motor.current += (motor.current_target - motor.current) * min(1.0, dt * 18.0)
                motor.current = clamp(
                    motor.current + self._rng.uniform(-0.004, 0.004), -20.0, 20.0
                )
                target_speed = motor.current * 450.0
                motor.speed += (target_speed - motor.speed) * min(1.0, dt * 7.0)
                motor.speed = clamp(
                    motor.speed + self._rng.uniform(-2.0, 2.0), -9500.0, 9500.0
                )
                motor.angle_deg = (motor.angle_deg + motor.speed * 6.0 * dt) % 360.0
                heat = abs(motor.current) * 0.16
                motor.temp += (heat - (motor.temp - 26.0) * 0.03) * dt
                motor.temp = clamp(motor.temp, 26.0, 110.0)
            else:
                motor.current_target = 0.0
                motor.current *= max(0.0, 1.0 - dt * 20.0)
                motor.speed *= max(0.0, 1.0 - dt * 3.0)

        for dm in self.dm_motors.values():
            dm.step(dt)

        if self._accumulated < 0.02:
            return
        self._accumulated = 0.0
        now = time.time()
        frames: list[CanFrame] = []
        index = 0
        for motor in self.motors.values():
            frames.append(
                CanFrame(
                    can_id=0x200 + motor.can_id,
                    data=motor.encode(),
                    direction=DIR_RX,
                    timestamp=now + index * 0.0002,
                    channel="SIM",
                )
            )
            index += 1
        for dm in self.dm_motors.values():
            frames.append(
                CanFrame(
                    can_id=dm.feedback_id,
                    data=dm.encode(),
                    direction=DIR_RX,
                    timestamp=now + index * 0.0002,
                    channel="SIM",
                )
            )
            index += 1
        self._frames += len(frames)
        self.frames_received.emit(frames)
