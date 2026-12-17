"""Advertisement parser dispatch tests."""

from custom_components.eufy_smart_scale_ble.bluetooth import create_advertisement_parser
from custom_components.eufy_smart_scale_ble.model_registry import get_model
from tests.fixtures.t9150_packets import FINAL_SAMPLE, LIVE_SAMPLE


def test_p3_parser_selects_newest_packet() -> None:
    model = get_model("eufy T9150")
    assert model is not None
    parser = create_advertisement_parser(model)
    assert parser is not None
    events = parser.parse({1: LIVE_SAMPLE, 2: FINAL_SAMPLE})
    assert len(events) == 1
    assert events[0].status == "locked"
    assert events[0].weight_kg == 72.35


def test_gatt_only_model_has_no_advertisement_parser() -> None:
    model = get_model("eufy T9120")
    assert model is not None
    assert create_advertisement_parser(model) is None


def test_unsequenced_packets_cannot_overwrite_by_map_order():
    from tests.fixtures.builders import (
        build_c20_packet,
        build_onebyone_advertisement,
        build_p2_advertisement,
    )

    for model_id, builder, kwargs in [
        ("eufy T9130", build_c20_packet, {"flags": 5}),
        ("eufy T9146", build_onebyone_advertisement, {"final": True}),
        ("eufy T9149", build_p2_advertisement, {"final": True}),
    ]:
        parser = create_advertisement_parser(get_model(model_id))
        assert parser is not None
        first = builder(weight_hundredths=6000, **kwargs)
        second = builder(weight_hundredths=8000, **kwargs)
        assert not parser.parse({1: first, 2: second})
        assert not parser.parse({2: second, 1: first})
        events = parser.parse({1: first, 2: first, 3: b"invalid"})
        assert len(events) == 1
        assert events[0].weight_kg == 60.0
