"""Motor protocol profiles for RoboMaster ESCs and DAMIAO joint motors.

Everything here is pure Python so it can be unit tested without Qt.  The UI
layer only consumes :class:`DecodedFrame` objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
import uuid

from .can_codec import (
    CanFrame,
    DIR_RX,
    clamp,
    decode_field,
    float_to_uint,
    format_float,
    hex_bytes,
    insert_bits,
    uint_to_float,
)
from .control import (
    CONTROL_MODES,
    PidGains,
    default_position_gains,
    default_speed_gains,
)

# Physical units: DJI current control is a signed 16-bit raw value; the C620
# maps +/-16384 onto +/-20 A, the C610 onto +/-10 A and GM6020 current mode
# onto +/-3 A.  Feedback frames report the raw current in the same scale.
MODEL_INFO: dict[str, dict] = {
    "m3508": {
        "name": "M3508 · C620",
        "short": "M3508",
        "family": "dji_current",
        "feedback_base": 0x200,
        "current_scale": 20.0 / 16384.0,
        "max_current": 20.0,
        "gauge_max": 9000.0,
        "gauge_unit": "rpm",
    },
    "m2006": {
        "name": "M2006 · C610",
        "short": "M2006",
        "family": "dji_current",
        "feedback_base": 0x200,
        "current_scale": 10.0 / 16384.0,
        "max_current": 10.0,
        "gauge_max": 1500.0,
        "gauge_unit": "rpm",
    },
    "gm6020": {
        "name": "GM6020",
        "short": "GM6020",
        "family": "dji_voltage",
        "feedback_base": 0x204,
        "current_scale": 3.0 / 16384.0,
        "max_current": 3.0,
        "max_voltage": 30000.0,
        "gauge_max": 320.0,
        "gauge_unit": "rpm",
    },
    "dm4310": {
        "name": "达妙 DM4310",
        "short": "DM4310",
        "family": "dm_mit",
        "feedback_base": None,
        "gauge_max": 12.5,
        "gauge_unit": "rad",
        "mapping": {
            "p_min": -12.5,
            "p_max": 12.5,
            "v_min": -30.0,
            "v_max": 30.0,
            "t_min": -10.0,
            "t_max": 10.0,
            "kp_min": 0.0,
            "kp_max": 500.0,
            "kd_min": 0.0,
            "kd_max": 5.0,
        },
    },
}

MODEL_ORDER = ("m3508", "m2006", "gm6020", "dm4310")

DEVICE_COLORS = (
    "#0ea5a4",
    "#2f7fe0",
    "#ef476f",
    "#f29f3c",
    "#8b5cf6",
    "#22a35a",
    "#d94f9a",
    "#0f8fa8",
)

DM_ERROR_TEXT = {
    0: "正常",
    1: "过压",
    2: "欠压",
    3: "过流",
    4: "MOS 过温",
    5: "线圈过温",
    6: "通信丢失",
    7: "过载",
    8: "编码器错误",
}

DM_ENABLE = 0xFC
DM_DISABLE = 0xFD
DM_SET_ZERO = 0xFE
DM_CLEAR_ERROR = 0xFB


def model_info(model: str) -> dict:
    return MODEL_INFO.get(model, MODEL_INFO["m3508"])


def is_dm(model: str) -> bool:
    return model_info(model).get("family") == "dm_mit"


# ---------------------------------------------------------------------------
# Device registry
# ---------------------------------------------------------------------------


@dataclass
class Device:
    key: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    model: str = "m3508"
    name: str = "M3508"
    can_id: int = 1
    feedback_id: int = 0
    color: str = DEVICE_COLORS[0]
    control_enabled: bool = True
    note: str = ""
    control_mode: str = "current"
    speed_pid: PidGains | None = None
    position_pid: PidGains | None = None

    def __post_init__(self) -> None:
        info = model_info(self.model)
        if not self.feedback_id:
            base = info.get("feedback_base")
            self.feedback_id = (base + self.can_id) if base is not None else self.can_id
        if self.control_mode not in self.control_modes:
            self.control_mode = "current"
        self.speed_pid = PidGains.from_any(
            self.speed_pid, default_speed_gains(self.actuator_max, self.speed_scale)
        )
        self.position_pid = PidGains.from_any(
            self.position_pid, default_position_gains(self.speed_scale)
        )

    # -- derived helpers ---------------------------------------------------
    @property
    def info(self) -> dict:
        return model_info(self.model)

    @property
    def family(self) -> str:
        return self.info.get("family", "dji_current")

    @property
    def is_dm(self) -> bool:
        return self.family == "dm_mit"

    @property
    def max_target(self) -> float:
        low, high = self.target_range()
        return max(abs(low), abs(high))

    @property
    def actuator_max(self) -> float:
        """Largest current / voltage command the actuator accepts."""
        if self.family == "dji_voltage":
            return float(self.info.get("max_voltage", 30000.0))
        return float(self.info.get("max_current", 20.0))

    @property
    def speed_scale(self) -> float:
        """Full-scale speed used by the gauge and the speed loop output limit."""
        return float(self.info.get("gauge_max", 9000.0))

    @property
    def control_modes(self) -> tuple[str, ...]:
        if self.is_dm:
            # MIT frames already carry an onboard position PD, so the studio
            # only sends the target position and lets the driver close the loop.
            return ("current",)
        return CONTROL_MODES

    def target_range(self) -> tuple[float, float]:
        if self.is_dm:
            limit = float(self.mapping["p_max"])
            return (-limit, limit)
        if self.control_mode == "position":
            return (-720.0, 720.0)
        if self.control_mode == "speed":
            limit = self.speed_scale
            return (-limit, limit)
        limit = self.actuator_max
        return (-limit, limit)

    @property
    def mapping(self) -> dict:
        merged = dict(self.info.get("mapping", {}))
        merged.update(getattr(self, "_mapping_override", {}) or {})
        return merged

    def set_mapping(self, mapping: dict) -> None:
        allowed = dict(self.info.get("mapping", {}))
        self._mapping_override = {
            key: float(value)
            for key, value in mapping.items()
            if key in allowed and isinstance(value, (int, float))
        }

    def target_unit(self) -> str:
        if self.is_dm:
            return "rad"
        if self.control_mode == "position":
            return "°"
        if self.control_mode == "speed":
            return "rpm"
        return "mV" if self.family == "dji_voltage" else "A"

    def set_control_mode(self, mode: str) -> str:
        """Clamp to a mode the model actually supports (DM is MIT only)."""
        self.control_mode = mode if mode in self.control_modes else "current"
        return self.control_mode

    def pid_gains(self, loop: str) -> PidGains:
        return self.position_pid if loop == "position" else self.speed_pid

    def set_pid_gains(self, loop: str, gains: PidGains) -> None:
        if loop == "position":
            self.position_pid = PidGains(gains.kp, gains.ki, gains.kd)
        else:
            self.speed_pid = PidGains(gains.kp, gains.ki, gains.kd)

    def raw_from_target(self, target: float) -> int:
        if self.family == "dji_voltage":
            return int(round(clamp(target, -30000.0, 30000.0)))
        scale = float(self.info.get("current_scale", 20.0 / 16384.0))
        maximum = float(self.info.get("max_current", 20.0))
        return int(round(clamp(target, -maximum, maximum) / scale))

    def target_from_raw(self, raw: int) -> float:
        if self.family == "dji_voltage":
            return float(raw)
        return raw * float(self.info.get("current_scale", 20.0 / 16384.0))

    # -- persistence -------------------------------------------------------
    def to_dict(self) -> dict:
        data = {
            "key": self.key,
            "model": self.model,
            "name": self.name,
            "can_id": self.can_id,
            "feedback_id": self.feedback_id,
            "color": self.color,
            "control_enabled": self.control_enabled,
            "note": self.note,
            "control_mode": self.control_mode,
            "speed_pid": self.speed_pid.as_list(),
            "position_pid": self.position_pid.as_list(),
        }
        if self.is_dm:
            data["mapping"] = self.mapping
        return data

    @staticmethod
    def from_dict(data: dict) -> "Device":
        device = Device(
            key=str(data.get("key") or uuid.uuid4().hex[:10]),
            model=str(data.get("model", "m3508")),
            name=str(data.get("name", "电机")),
            can_id=int(data.get("can_id", 1)),
            feedback_id=int(data.get("feedback_id", 0) or 0),
            color=str(data.get("color", DEVICE_COLORS[0])),
            control_enabled=bool(data.get("control_enabled", True)),
            note=str(data.get("note", "")),
            control_mode=str(data.get("control_mode", "current")),
            speed_pid=PidGains.from_any(data.get("speed_pid")) if data.get("speed_pid") else None,
            position_pid=(
                PidGains.from_any(data.get("position_pid"))
                if data.get("position_pid")
                else None
            ),
        )
        if device.model not in MODEL_INFO:
            device.model = "m3508"
        if device.is_dm and isinstance(data.get("mapping"), dict):
            device.set_mapping(data["mapping"])
        return device


@dataclass
class SignalSpec:
    name: str
    start_bit: int = 0
    length: int = 8
    signed: bool = False
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""
    byte_order: str = "little"
    decimals: int = 3

    def decode(self, data: bytes) -> tuple[int, float]:
        raw = decode_field(
            data,
            self.start_bit,
            self.length,
            signed=self.signed,
            byte_order=self.byte_order,
        )
        return raw, raw * self.scale + self.offset

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "start_bit": self.start_bit,
            "length": self.length,
            "signed": self.signed,
            "scale": self.scale,
            "offset": self.offset,
            "unit": self.unit,
            "byte_order": self.byte_order,
            "decimals": self.decimals,
        }

    @staticmethod
    def from_dict(data: dict) -> "SignalSpec":
        length = int(clamp(int(data.get("length", 8)), 1, 64))
        start = int(clamp(int(data.get("start_bit", 0)), 0, 63))
        return SignalSpec(
            name=str(data.get("name", "信号")),
            start_bit=start,
            length=min(length, 64 - start),
            signed=bool(data.get("signed", False)),
            scale=float(data.get("scale", 1.0) or 1.0),
            offset=float(data.get("offset", 0.0) or 0.0),
            unit=str(data.get("unit", "")),
            byte_order="big" if data.get("byte_order") == "big" else "little",
            decimals=int(clamp(int(data.get("decimals", 3)), 0, 8)),
        )


@dataclass
class FrameRule:
    can_id: int
    name: str = "自定义帧"
    extended: bool = False
    signals: list[SignalSpec] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "can_id": self.can_id,
            "name": self.name,
            "extended": self.extended,
            "signals": [signal.to_dict() for signal in self.signals],
        }

    @staticmethod
    def from_dict(data: dict) -> "FrameRule":
        return FrameRule(
            can_id=int(data.get("can_id", 0)),
            name=str(data.get("name", "自定义帧")),
            extended=bool(data.get("extended", False)),
            signals=[SignalSpec.from_dict(item) for item in data.get("signals", [])],
        )


@dataclass
class DecodedFrame:
    title: str
    subtitle: str = ""
    fields: list[tuple[str, str, str]] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    device_key: str | None = None
    family: str = "unknown"
    summary: str = ""

    def field_text(self) -> str:
        return " · ".join(
            f"{name} {value}{unit}" for name, value, unit in self.fields[:4]
        )


class Rig:
    """Configured devices plus custom decode rules."""

    def __init__(self) -> None:
        self.devices: list[Device] = []
        self.rules: list[FrameRule] = []

    # -- device management -------------------------------------------------
    def add(self, device: Device) -> Device:
        if not device.color:
            device.color = DEVICE_COLORS[len(self.devices) % len(DEVICE_COLORS)]
        self.devices.append(device)
        return device

    def remove(self, key: str) -> None:
        self.devices = [device for device in self.devices if device.key != key]

    def get(self, key: str | None) -> Device | None:
        for device in self.devices:
            if device.key == key:
                return device
        return None

    def device_for_feedback(self, can_id: int) -> Device | None:
        for device in self.devices:
            if device.feedback_id == can_id:
                return device
        return None

    def device_for_control(self, can_id: int) -> Device | None:
        for device in self.devices:
            if device.can_id == can_id and device.family != "dm_mit":
                return device
        return None

    def dm_for_control(self, can_id: int) -> Device | None:
        for device in self.devices:
            if device.can_id == can_id and device.is_dm:
                return device
        return None

    def next_color(self) -> str:
        return DEVICE_COLORS[len(self.devices) % len(DEVICE_COLORS)]

    def next_device_number(self, model: str = "m3508") -> int:
        used = {device.can_id for device in self.devices if device.family != "dm_mit"}
        for candidate in range(1, 9):
            if candidate not in used:
                return candidate
        return 8

    # -- decoding ----------------------------------------------------------
    def decode(self, frame: CanFrame) -> DecodedFrame:
        device = self.device_for_feedback(frame.can_id)
        if device is not None:
            if device.is_dm:
                return decode_dm_feedback(frame, device)
            return decode_dji_feedback(frame, device)

        # A user rule always wins over the "unknown DJI feedback" heuristic:
        # the rule names the signals explicitly, the heuristic only guesses.
        for rule in self.rules:
            if rule.can_id == frame.can_id and rule.extended == frame.extended:
                return decode_custom(frame, rule)

        if 0x201 <= frame.can_id <= 0x20B and not frame.extended:
            return decode_dji_feedback(frame, None)

        return DecodedFrame(
            title="未识别帧",
            subtitle="可在右侧「自定义帧 → 解析」中为该 ID 添加信号定义",
            fields=[
                ("ID", f"0x{frame.can_id:X}", ""),
                ("长度", f"{frame.dlc} 字节", ""),
                ("数据", frame.data_hex or "—", ""),
            ],
            summary="未识别",
            family="unknown",
        )

    # -- control frames ----------------------------------------------------
    def build_control_frames(self, targets: dict[str, float]) -> list[CanFrame]:
        """Build DJI group frames and DM MIT frames from per-device targets."""
        frames: list[CanFrame] = []
        groups: dict[tuple[str, int], bytearray] = {}
        for device in self.devices:
            if not device.control_enabled:
                continue
            if device.family == "dm_mit":
                if device.key not in targets:
                    continue
                target = targets.get(device.key, 0.0)
                mapping = device.mapping
                frame = encode_dm_mit(
                    device.can_id,
                    target,
                    0.0,
                    float(mapping.get("kp_min", 0.0)) + 20.0,
                    1.0,
                    0.0,
                    mapping,
                )
                frames.append(frame)
                continue

            slot = int(clamp(device.can_id, 1, 8))
            group = 0 if slot <= 4 else 1
            raw = device.raw_from_target(targets.get(device.key, 0.0))
            payload = groups.setdefault((device.family, group), bytearray(8))
            offset = (slot - 1) % 4 * 2
            payload[offset : offset + 2] = int(clamp(raw, -32768, 32767)).to_bytes(
                2, "big", signed=True
            )

        frames_by_id: dict[int, tuple[str, bytes]] = {}
        for (family, group), payload in groups.items():
            if family == "dji_voltage":
                can_id = 0x1FF if group == 0 else 0x2FF
            else:
                can_id = 0x200 if group == 0 else 0x1FF
            existing = frames_by_id.get(can_id)
            if existing is not None and existing[0] != family and family == "dji_current":
                # C620 group 2 shares 0x1FF with GM6020 group 1.  Keep the
                # voltage frame instead of sending ambiguous bytes.
                continue
            frames_by_id[can_id] = (family, bytes(payload))
        for can_id, (_family, payload) in frames_by_id.items():
            frames.append(CanFrame(can_id=can_id, data=payload, direction="TX"))
        return frames

    def to_document(self) -> dict:
        return {
            "devices": [device.to_dict() for device in self.devices],
            "rules": [rule.to_dict() for rule in self.rules],
        }

    def load_document(self, document: dict) -> None:
        devices = [
            Device.from_dict(item)
            for item in document.get("devices", [])
            if isinstance(item, dict)
        ]
        rules = [
            FrameRule.from_dict(item)
            for item in document.get("rules", [])
            if isinstance(item, dict)
        ]
        self.devices = devices
        self.rules = rules


def default_rig() -> Rig:
    rig = Rig()
    for can_id in range(1, 5):
        rig.add(
            Device(
                model="m3508",
                name=f"M3508 #{can_id}",
                can_id=can_id,
                color=DEVICE_COLORS[can_id - 1],
            )
        )
    rig.add(
        Device(
            model="dm4310",
            name="DM4310 关节",
            can_id=0x01,
            feedback_id=0x10,
            color=DEVICE_COLORS[4],
        )
    )
    return rig


# ---------------------------------------------------------------------------
# DJI RoboMaster decoding / encoding
# ---------------------------------------------------------------------------


def decode_dji_feedback(frame: CanFrame, device: Device | None) -> DecodedFrame:
    data = frame.data
    if len(data) < 7:
        return DecodedFrame(
            title="DJI 反馈（长度异常）",
            subtitle=f"ID 0x{frame.can_id:X} · 期望 7~8 字节",
            fields=[("数据", frame.data_hex, "")],
            summary="长度异常",
        )
    angle_raw = int.from_bytes(data[0:2], "big")
    speed = int.from_bytes(data[2:4], "big", signed=True)
    current_raw = int.from_bytes(data[4:6], "big", signed=True)
    temp = data[6]
    if device is not None:
        info = device.info
        title = device.name
        subtitle = f"{info['name']} · 反馈 0x{frame.can_id:03X}"
        family = device.family
        scale = float(info.get("current_scale", 20.0 / 16384.0))
        color_key = device.key
    else:
        info = MODEL_INFO["m3508"]
        title = f"DJI 电调反馈 · ID {frame.can_id - 0x200}"
        subtitle = f"未登记设备 · 按 C620 量程解析 · 0x{frame.can_id:03X}"
        family = "dji_current"
        scale = float(info["current_scale"])
        color_key = None
    current = current_raw * scale
    angle = angle_raw * 360.0 / 8191.0
    fields = [
        ("机械角", f"{angle:.2f}", "°"),
        ("转速", f"{speed:,}", "rpm"),
        ("电流", format_float(current, 2), "A"),
        ("温度", f"{temp}", "°C"),
    ]
    metrics = {
        "angle_deg": angle,
        "speed_rpm": float(speed),
        "current_a": current,
        "temp_c": float(temp),
        "raw": float(current_raw),
    }
    summary = f"{speed:,} rpm · {current:.2f} A · {temp}°C"
    return DecodedFrame(
        title=title,
        subtitle=subtitle,
        fields=fields,
        metrics=metrics,
        device_key=color_key,
        family=family,
        summary=summary,
    )


def encode_dji_raw(can_id: int, entries: list[tuple[int, int]]) -> CanFrame:
    """Encode ``(motor_id, raw)`` pairs into a 4-slot DJI control frame."""
    payload = bytearray(8)
    for motor_id, raw in entries:
        slot = int(clamp(motor_id, 1, 8))
        offset = (slot - 1) % 4 * 2
        payload[offset : offset + 2] = int(clamp(raw, -32768, 32767)).to_bytes(
            2, "big", signed=True
        )
    return CanFrame(can_id=can_id, data=bytes(payload), direction="TX")


# ---------------------------------------------------------------------------
# DAMIAO MIT decoding / encoding
# ---------------------------------------------------------------------------


def dm_special_frame(can_id: int, command: int) -> CanFrame:
    payload = bytes([0xFF] * 7 + [command])
    return CanFrame(can_id=can_id, data=payload, direction="TX")


def encode_dm_mit(
    can_id: int,
    position: float,
    velocity: float = 0.0,
    kp: float = 0.0,
    kd: float = 0.0,
    torque: float = 0.0,
    mapping: dict | None = None,
) -> CanFrame:
    limits = dict(MODEL_INFO["dm4310"]["mapping"])
    if mapping:
        limits.update(mapping)
    p = float_to_uint(position, limits["p_min"], limits["p_max"], 16)
    v = float_to_uint(velocity, limits["v_min"], limits["v_max"], 12)
    kp_raw = float_to_uint(kp, limits["kp_min"], limits["kp_max"], 12)
    kd_raw = float_to_uint(kd, limits["kd_min"], limits["kd_max"], 12)
    t = float_to_uint(torque, limits["t_min"], limits["t_max"], 12)
    data = bytes(
        (
            (p >> 8) & 0xFF,
            p & 0xFF,
            (v >> 4) & 0xFF,
            ((v & 0xF) << 4) | ((kp_raw >> 8) & 0xF),
            kp_raw & 0xFF,
            (kd_raw >> 4) & 0xFF,
            ((kd_raw & 0xF) << 4) | ((t >> 8) & 0xF),
            t & 0xFF,
        )
    )
    return CanFrame(can_id=can_id, data=data, direction="TX")


def decode_dm_feedback(frame: CanFrame, device: Device | None) -> DecodedFrame:
    data = frame.data
    if len(data) < 8:
        return DecodedFrame(
            title="DM 反馈（长度异常）",
            subtitle=f"期望 8 字节，实际 {len(data)}",
            fields=[("数据", frame.data_hex, "")],
            summary="长度异常",
        )
    mapping = device.mapping if device is not None else MODEL_INFO["dm4310"]["mapping"]
    motor_id = data[0] >> 4
    error = data[0] & 0x0F
    position_raw = (data[1] << 8) | data[2]
    velocity_raw = (data[3] << 4) | (data[4] >> 4)
    torque_raw = ((data[4] & 0x0F) << 8) | data[5]
    t_mos = data[6]
    t_rotor = data[7]
    position = uint_to_float(position_raw, mapping["p_min"], mapping["p_max"], 16)
    velocity = uint_to_float(velocity_raw, mapping["v_min"], mapping["v_max"], 12)
    torque = uint_to_float(torque_raw, mapping["t_min"], mapping["t_max"], 12)
    title = device.name if device is not None else f"DM 电机 · ID {motor_id}"
    subtitle = (
        f"{model_info(device.model)['name'] if device else '达妙 MIT'} · "
        f"状态字节 0x{data[0]:02X}"
    )
    fields = [
        ("位置", f"{position:.3f}", "rad"),
        ("速度", f"{velocity:.2f}", "rad/s"),
        ("力矩", f"{torque:.2f}", "Nm"),
        ("MOS 温度", f"{t_mos}", "°C"),
        ("线圈温度", f"{t_rotor}", "°C"),
        ("状态", DM_ERROR_TEXT.get(error, "保留"), ""),
    ]
    metrics = {
        "position_rad": position,
        "velocity_rad_s": velocity,
        "torque_nm": torque,
        "t_mos": float(t_mos),
        "t_rotor": float(t_rotor),
        "error": float(error),
    }
    summary = f"{position:.2f} rad · {velocity:.1f} rad/s · {t_rotor}°C"
    if error:
        summary += f" · {DM_ERROR_TEXT.get(error, '异常')}"
    return DecodedFrame(
        title=title,
        subtitle=subtitle,
        fields=fields,
        metrics=metrics,
        device_key=device.key if device else None,
        family="dm_mit",
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Custom rules
# ---------------------------------------------------------------------------


def decode_custom(frame: CanFrame, rule: FrameRule) -> DecodedFrame:
    fields: list[tuple[str, str, str]] = []
    metrics: dict[str, float] = {}
    for index, signal in enumerate(rule.signals):
        if not signal.name:
            continue
        raw, physical = signal.decode(frame.data)
        fields.append((signal.name, format_float(physical, signal.decimals), signal.unit))
        metrics[f"signal_{index}"] = physical
        metrics[f"signal_{index}_raw"] = float(raw)
    if not fields:
        fields = [("数据", frame.data_hex or "—", "")]
    summary = " · ".join(f"{name} {value}{unit}" for name, value, unit in fields[:3])
    return DecodedFrame(
        title=rule.name,
        subtitle=f"自定义解析 · 0x{frame.can_id:03X} · {len(rule.signals)} 个信号",
        fields=fields,
        metrics=metrics,
        family="custom",
        summary=summary,
    )


def custom_signal_preview(rule: FrameRule, data: bytes) -> list[tuple[str, str, str]]:
    fields: list[tuple[str, str, str]] = []
    for signal in rule.signals:
        _raw, physical = signal.decode(data)
        fields.append((signal.name, format_float(physical, signal.decimals), signal.unit))
    return fields


def describe_control_frame(frame: CanFrame, rig: Rig) -> str:
    """Short human summary for a transmitted frame (used in the frame list)."""
    if frame.can_id in (0x200, 0x1FF, 0x2FF):
        values = []
        for slot in range(4):
            raw = int.from_bytes(frame.data[slot * 2 : slot * 2 + 2], "big", signed=True)
            values.append(str(raw))
        label = {0x200: "电机组 1-4", 0x1FF: "电机组 5-8 / 6020 1-4", 0x2FF: "6020 5-7"}[frame.can_id]
        return f"{label} 控制 · {' / '.join(values)}"
    if rig.device_for_feedback(frame.can_id) is not None or rig.dm_for_control(frame.can_id) is not None:
        device = rig.device_for_feedback(frame.can_id) or rig.dm_for_control(frame.can_id)
        if device is not None and device.is_dm:
            if frame.data[:7] == b"\xff" * 7:
                command = frame.data[7]
                if command == DM_ENABLE:
                    return "DM 使能"
                if command == DM_DISABLE:
                    return "DM 失能"
                if command == DM_SET_ZERO:
                    return "DM 设置零点"
                if command == DM_CLEAR_ERROR:
                    return "DM 清除错误"
            motor_id = frame.data[0] >> 4
            return f"DM MIT 控制 · 电机 {motor_id}"
    return f"数据帧 · {frame.data_hex or '空'}"
