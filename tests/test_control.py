"""Unit tests for the PID loops and per-motor control modes."""

from __future__ import annotations

import pytest

from can_studio.core.control import (
    PidGains,
    PidLoop,
    default_position_gains,
    default_speed_gains,
    wrap_degrees,
)
from can_studio.core.protocols import Device, Rig, default_rig


def test_pid_proportional_and_clamp():
    loop = PidLoop(PidGains(2.0, 0.0, 0.0))
    assert loop.update(3.0, 0.02, 100.0) == pytest.approx(6.0)
    assert loop.update(99.0, 0.02, 10.0) == pytest.approx(10.0)
    assert loop.update(-99.0, 0.02, 10.0) == pytest.approx(-10.0)


def test_pid_integral_removes_steady_state_error():
    loop = PidLoop(PidGains(0.0, 1.0, 0.0))
    for _ in range(10):
        loop.update(0.5, 0.1, 100.0)
    assert loop.integral == pytest.approx(0.5)
    assert loop.update(0.5, 0.1, 100.0) > 0.5


def test_pid_integral_does_not_wind_up_when_saturated():
    loop = PidLoop(PidGains(10.0, 1.0, 0.0))
    for _ in range(50):
        loop.update(10.0, 0.02, 5.0)
    assert abs(loop.integral) < 1e-6


def test_pid_deadband_holds_setpoint():
    loop = PidLoop(PidGains(5.0, 0.5, 0.0))
    assert loop.update(0.4, 0.02, 100.0, deadband=1.0) == 0.0
    assert loop.update(2.0, 0.02, 100.0, deadband=1.0) == pytest.approx(10.0, abs=0.05)


def test_pid_ignores_non_positive_dt():
    loop = PidLoop(PidGains(1.0, 0.0, 0.0))
    assert loop.update(5.0, 0.0, 100.0) == 0.0
    assert loop.update(5.0, -0.1, 100.0) == 0.0


def test_default_gains_scale_with_model():
    speed = default_speed_gains(20.0, 9000.0)
    assert speed.kp == pytest.approx(20.0 / 9000.0 * 1.5)
    assert speed.ki > 0
    assert default_position_gains(9000.0).kp > 0
    assert default_position_gains(0.0).kp == 0.0


def test_wrap_degrees_shortest_path():
    assert wrap_degrees(350.0, 10.0) == pytest.approx(20.0)
    assert wrap_degrees(10.0, 350.0) == pytest.approx(-20.0)
    assert wrap_degrees(0.0, 180.0) == pytest.approx(180.0)


def test_device_mode_changes_unit_and_range():
    device = Device(model="m3508", can_id=1)
    assert device.control_mode == "current"
    assert device.target_unit() == "A"
    assert device.target_range() == (-20.0, 20.0)

    device.control_mode = "speed"
    assert device.target_unit() == "rpm"
    assert device.target_range() == (-9000.0, 9000.0)
    assert device.max_target == 9000.0

    device.control_mode = "position"
    assert device.target_unit() == "°"
    assert device.target_range() == (-720.0, 720.0)


def test_gm6020_uses_millivolts_and_single_mode_for_dm():
    gimbal = Device(model="gm6020", can_id=1)
    assert gimbal.target_unit() == "mV"
    assert gimbal.actuator_max == 30000.0
    assert gimbal.control_modes == ("current", "speed", "position")

    joint = Device(model="dm4310", can_id=1)
    assert joint.control_modes == ("current",)
    assert joint.target_unit() == "rad"
    assert joint.set_control_mode("speed") == "current"


def test_control_config_survives_document_round_trip():
    rig = Rig()
    device = Device(model="m3508", name="底盘", can_id=1)
    device.control_mode = "position"
    device.set_pid_gains("speed", PidGains(0.01, 0.002, 0.0005))
    device.set_pid_gains("position", PidGains(2.5, 0.1, 0.02))
    rig.add(device)

    restored = Rig()
    restored.load_document(rig.to_document())
    copy = restored.devices[0]
    assert copy.control_mode == "position"
    assert copy.speed_pid.as_list() == pytest.approx([0.01, 0.002, 0.0005])
    assert copy.position_pid.as_list() == pytest.approx([2.5, 0.1, 0.02])


def test_plain_rig_starts_empty():
    assert Rig().devices == []
    assert len(default_rig().devices) == 5


def test_speed_mode_targets_reach_group_frames():
    rig = Rig()
    device = Device(model="m3508", can_id=2)
    device.control_mode = "speed"
    rig.add(device)
    frames = rig.build_control_frames({device.key: 6.0})
    assert frames[0].can_id == 0x200
    assert int.from_bytes(frames[0].data[2:4], "big", signed=True) == round(6.0 / (20 / 16384))
