"""Unit tests for RoboMaster and DAMIAO protocol handling."""

from __future__ import annotations

import pytest

from can_studio.core.can_codec import CanFrame, float_to_uint, hex_bytes
from can_studio.core.protocols import (
    DM_DISABLE,
    DM_ENABLE,
    DM_SET_ZERO,
    Device,
    FrameRule,
    Rig,
    SignalSpec,
    default_rig,
    dm_special_frame,
    encode_dm_mit,
    model_info,
)


def test_default_rig_feedback_mapping():
    rig = default_rig()
    assert len(rig.devices) == 5
    dji = rig.device_for_feedback(0x201)
    assert dji is not None and dji.can_id == 1
    dm = rig.device_for_feedback(0x10)
    assert dm is not None and dm.is_dm and dm.can_id == 0x01
    assert model_info("m3508")["current_scale"] == pytest.approx(20 / 16384)


def test_dji_feedback_decode():
    data = bytes([0x04, 0x00, 0x0B, 0xB8, 0x10, 0x00, 0x2D, 0x00])
    rig = default_rig()
    decoded = rig.decode(CanFrame(can_id=0x201, data=data))
    assert decoded.title == "M3508 #1"
    assert decoded.metrics["speed_rpm"] == 3000
    assert decoded.metrics["current_a"] == pytest.approx(5.0)
    assert decoded.metrics["temp_c"] == 45
    assert decoded.metrics["angle_deg"] == pytest.approx(1024 * 360 / 8191, abs=1e-6)


def test_unregistered_dji_feedback_still_decodes():
    data = bytes([0x00, 0x00, 0x00, 0x64, 0x00, 0x00, 0x1E, 0x00])
    rig = Rig()
    decoded = rig.decode(CanFrame(can_id=0x208, data=data))
    assert "DJI" in decoded.title
    assert decoded.metrics["speed_rpm"] == 100


def test_dm_mit_encode_bit_layout():
    frame = encode_dm_mit(0x01, 2.0, 0.0, 20.0, 1.0, 0.0)
    assert frame.can_id == 0x01
    payload = frame.data
    assert len(payload) == 8
    p = float_to_uint(2.0, -12.5, 12.5, 16)
    v = float_to_uint(0.0, -30.0, 30.0, 12)
    kp = float_to_uint(20.0, 0.0, 500.0, 12)
    kd = float_to_uint(1.0, 0.0, 5.0, 12)
    t = float_to_uint(0.0, -10.0, 10.0, 12)
    assert payload[0] == p >> 8
    assert payload[1] == p & 0xFF
    assert payload[2] == (v >> 4) & 0xFF
    assert payload[3] == ((v & 0xF) << 4) | (kp >> 8)
    assert payload[4] == kp & 0xFF
    assert payload[5] == (kd >> 4) & 0xFF
    assert payload[6] == ((kd & 0xF) << 4) | (t >> 8)
    assert payload[7] == t & 0xFF


def test_dm_feedback_decode():
    device = Device(model="dm4310", name="DM", can_id=1, feedback_id=0x10)
    position_raw = float_to_uint(1.25, -12.5, 12.5, 16)
    velocity_raw = float_to_uint(3.0, -30.0, 30.0, 12)
    torque_raw = float_to_uint(1.5, -10.0, 10.0, 12)
    payload = bytes(
        (
            (1 << 4) | 0,
            (position_raw >> 8) & 0xFF,
            position_raw & 0xFF,
            (velocity_raw >> 4) & 0xFF,
            ((velocity_raw & 0xF) << 4) | (torque_raw >> 8),
            torque_raw & 0xFF,
            41,
            47,
        )
    )
    rig = Rig()
    rig.add(device)
    decoded = rig.decode(CanFrame(can_id=0x10, data=payload))
    assert decoded.title == "DM"
    assert decoded.metrics["position_rad"] == pytest.approx(1.25, abs=0.002)
    assert decoded.metrics["velocity_rad_s"] == pytest.approx(3.0, abs=0.02)
    assert decoded.metrics["torque_nm"] == pytest.approx(1.5, abs=0.01)
    assert decoded.metrics["t_mos"] == 41
    assert decoded.metrics["t_rotor"] == 47
    assert decoded.metrics["error"] == 0


def test_dm_special_frames():
    assert dm_special_frame(0x01, DM_ENABLE).data == b"\xff" * 7 + b"\xfc"
    assert dm_special_frame(0x01, DM_DISABLE).data == b"\xff" * 7 + b"\xfd"
    assert dm_special_frame(0x01, DM_SET_ZERO).data == b"\xff" * 7 + b"\xfe"


def test_custom_rule_decoding():
    rule = FrameRule(
        can_id=0x321,
        name="电池",
        signals=[
            SignalSpec("电压", 0, 16, scale=0.1, unit="V"),
            SignalSpec("温度", 16, 8, signed=False, offset=-40, unit="°C"),
            SignalSpec("电流", 24, 16, signed=True, scale=0.01, unit="A"),
        ],
    )
    data = bytes([0x10, 0x27, 50, 0x9C, 0xFF, 0x00, 0x00, 0x00])
    rig = Rig()
    rig.rules.append(rule)
    decoded = rig.decode(CanFrame(can_id=0x321, data=data))
    assert decoded.title == "电池"
    assert decoded.metrics["signal_0"] == pytest.approx(1000.0)
    assert decoded.metrics["signal_1"] == pytest.approx(10.0)
    assert decoded.metrics["signal_2"] == pytest.approx(-1.0)


def test_custom_rule_beats_unregistered_dji_heuristic():
    data = bytes([0x04, 0x00, 0x0B, 0xB8, 0x10, 0x00, 0x2D, 0x00])
    rig = Rig()
    rig.rules.append(
        FrameRule(
            can_id=0x201,
            name="厂商自定义",
            signals=[SignalSpec("值", 0, 16, scale=1.0)],
        )
    )
    decoded = rig.decode(CanFrame(can_id=0x201, data=data))
    assert decoded.title == "厂商自定义"

    plain = Rig()
    assert "DJI" in plain.decode(CanFrame(can_id=0x201, data=data)).title


def test_control_frames_current_group():
    rig = Rig()
    for can_id in range(1, 5):
        rig.add(Device(model="m3508", can_id=can_id, name=f"M{can_id}"))
    targets = {device.key: 20.0 for device in rig.devices}
    frames = rig.build_control_frames(targets)
    assert len(frames) == 1
    frame = frames[0]
    assert frame.can_id == 0x200
    assert frame.data == b"\x40\x00" * 4


def test_control_frames_dm_requires_target():
    rig = Rig()
    device = Device(model="dm4310", can_id=0x01, feedback_id=0x10)
    rig.add(device)
    assert rig.build_control_frames({}) == []
    frames = rig.build_control_frames({device.key: 1.0})
    assert len(frames) == 1
    assert frames[0].can_id == 0x01


def test_gm6020_feedback_id_and_voltage_group():
    device = Device(model="gm6020", name="云台", can_id=1)
    assert device.feedback_id == 0x205
    rig = Rig()
    rig.add(device)
    frames = rig.build_control_frames({device.key: 3000.0})
    assert frames[0].can_id == 0x1FF
    assert int.from_bytes(frames[0].data[0:2], "big", signed=True) == 3000


def test_mixed_gm6020_keeps_dji_current_group_separate():
    rig = Rig()
    m3508 = Device(model="m3508", can_id=1)
    gm6020 = Device(model="gm6020", can_id=1)
    rig.add(m3508)
    rig.add(gm6020)
    frames = rig.build_control_frames({m3508.key: 10.0, gm6020.key: 5000.0})
    ids = sorted(frame.can_id for frame in frames)
    assert ids == [0x1FF, 0x200]
    by_id = {frame.can_id: frame for frame in frames}
    assert int.from_bytes(by_id[0x200].data[0:2], "big", signed=True) == round(10 / 20 * 16384)
    assert int.from_bytes(by_id[0x1FF].data[0:2], "big", signed=True) == 5000


def test_rig_document_round_trip():
    rig = default_rig()
    rig.rules.append(FrameRule(can_id=0x321, name="电池", signals=[SignalSpec("电压", 0, 16, scale=0.1)]))
    document = rig.to_document()
    restored = Rig()
    restored.load_document(document)
    assert len(restored.devices) == len(rig.devices)
    assert restored.rules[0].name == "电池"
    assert restored.devices[0].feedback_id == rig.devices[0].feedback_id
    dm = restored.devices[-1]
    assert dm.is_dm and dm.can_id == 0x01 and dm.feedback_id == 0x10


def test_control_frame_summary():
    from can_studio.core.protocols import describe_control_frame

    rig = default_rig()
    frame = CanFrame(can_id=0x200, data=(b"\x00\x10" * 4), direction="TX")
    summary = describe_control_frame(frame, rig)
    assert "电机组" in summary
    assert "16" in summary
