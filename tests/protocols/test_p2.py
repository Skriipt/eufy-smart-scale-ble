"""Synthetic tests for the passive P2 protocol."""

from custom_components.eufy_smart_scale_ble.protocols.base import MeasurementPhase
from custom_components.eufy_smart_scale_ble.protocols.p2 import parse_p2_advertisement
from tests.fixtures.builders import build_p2_advertisement


def test_p2_weight_does_not_expose_opaque_field_as_impedance() -> None:
    event = parse_p2_advertisement(
        build_p2_advertisement(
            weight_hundredths=6432,
            final=True,
            opaque_field=0xFEDCBA,
        ),
        supports_heart_rate=False,
    )
    assert event is not None
    assert event.weight_kg == 64.32
    assert event.impedance_ohm is None


def test_p2_pro_heart_rate_is_model_gated() -> None:
    raw = build_p2_advertisement(weight_hundredths=6432, final=True, heart_rate=88)
    assert parse_p2_advertisement(raw, supports_heart_rate=False).heart_rate_bpm is None
    assert parse_p2_advertisement(raw, supports_heart_rate=True).heart_rate_bpm == 88


def test_advertisement_rejects_bad_types_shapes_headers_and_weight() -> None:
    assert parse_p2_advertisement("not-bytes", supports_heart_rate=True) is None
    assert parse_p2_advertisement(bytes(18), supports_heart_rate=True) is None

    wrong_header = bytearray(build_p2_advertisement(weight_hundredths=6432, final=True))
    wrong_header[6] = 0
    assert parse_p2_advertisement(wrong_header, supports_heart_rate=True) is None

    invalid_weight = build_p2_advertisement(weight_hundredths=0, final=True)
    assert parse_p2_advertisement(invalid_weight, supports_heart_rate=True) is None


def test_live_advertisement_ignores_invalid_heart_rate() -> None:
    raw = build_p2_advertisement(weight_hundredths=6432, final=False, heart_rate=10)
    event = parse_p2_advertisement(raw, supports_heart_rate=True)
    assert event is not None
    assert event.phase is MeasurementPhase.LIVE
    assert event.heart_rate_bpm is None


def test_heart_rate_requires_protocol_marker() -> None:
    raw = build_p2_advertisement(weight_hundredths=6432, final=True)
    event = parse_p2_advertisement(raw, supports_heart_rate=True)
    assert event is not None
    assert event.heart_rate_bpm is None
