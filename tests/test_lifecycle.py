"""Home Assistant lifecycle checks using synthetic Bluetooth advertisements."""

from datetime import timedelta
from time import monotonic

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components import bluetooth
from homeassistant.const import CONF_MODEL
from homeassistant.helpers.discovery_flow import DiscoveryKey
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eufy_smart_scale_ble.body_composition import BodyMeasurement
from custom_components.eufy_smart_scale_ble.const import DOMAIN
from custom_components.eufy_smart_scale_ble.storage import (
    async_load_measurement,
    async_save_measurement,
)
from tests.fixtures.builders import build_p3_packet

ADDRESS = ":".join(("02", "00", "00", "00", "00", "42"))
P3 = "eufy T9150"


def advertisement(model, packet=b"", *, connectable=False, age=0):
    device = BLEDevice(ADDRESS, model, {})
    adv = AdvertisementData(
        local_name=model,
        manufacturer_data={1: packet} if packet else {},
        service_data={},
        service_uuids=[],
        tx_power=None,
        rssi=-50,
        platform_data=(),
    )
    return bluetooth.BluetoothServiceInfoBleak.from_device_and_advertisement_data(
        device, adv, "synthetic", monotonic() - age, connectable
    )


def add_scale(hass, model=P3, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={CONF_MODEL: model},
        options=options or {},
        discovery_keys={
            "bluetooth": (DiscoveryKey(domain="bluetooth", key=ADDRESS, version=1),)
        },
    )
    entry.add_to_hass(hass)
    return entry


async def setup_scale(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def p3_final(sequence, weight):
    return build_p3_packet(
        sequence=sequence,
        status=0xE5,
        weight_hundredths=weight,
        impedance_tenths=5000,
    )


async def test_reload_preserves_newer_weight_and_pair(hass):
    entry = add_scale(hass)
    await setup_scale(hass, entry)
    receive = bluetooth.async_get_advertisement_callback(hass)
    for packet in (p3_final(42, 8000), p3_final(41, 6000)):
        receive(advertisement(P3, packet))
        await hass.async_block_till_done()
    before = await async_load_measurement(hass, entry.entry_id)
    assert before.weight_kg == 80
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await async_load_measurement(hass, entry.entry_id) == before
    assert float(hass.states.get("sensor.eufy_smart_scale_p3_weight").state) == 80
    # Another delayed packet after reload must still respect the accepted counter.
    receive(advertisement(P3, p3_final(40, 5500)))
    await hass.async_block_till_done()
    assert await async_load_measurement(hass, entry.entry_id) == before
    receive(advertisement(P3, p3_final(43, 8050)))
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.eufy_smart_scale_p3_weight").state) == 80.5


async def test_cached_advertisement_cannot_redate_saved_measurement(hass):
    assert await async_setup_component(hass, "bluetooth_adapters", {})
    entry = add_scale(hass)
    old = BodyMeasurement(70.0, 500.0, dt_util.utcnow() - timedelta(seconds=40))
    await async_save_measurement(hass, entry.entry_id, old)
    bluetooth.async_get_advertisement_callback(hass)(
        advertisement(P3, p3_final(41, 7000), age=40)
    )
    await setup_scale(hass, entry)
    assert await async_load_measurement(hass, entry.entry_id) == old


async def test_unchanged_connectable_advertisement_wakes_gatt_again(hass, monkeypatch):
    """HA drops identical payload callbacks but refreshes the last-seen time."""
    from unittest.mock import AsyncMock, Mock

    from homeassistant.helpers import event

    from custom_components.eufy_smart_scale_ble import gatt

    assert await async_setup_component(hass, "bluetooth_adapters", {})
    scheduled = []
    cancel = Mock()
    schedule = event.async_track_time_interval

    def track(hass, action, interval, **kwargs):
        if interval == timedelta(seconds=2):
            scheduled.append(action)
            return cancel
        return schedule(hass, action, interval, **kwargs)

    monkeypatch.setattr(event, "async_track_time_interval", track)
    attempt = AsyncMock(side_effect=RuntimeError("synthetic transport failure"))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", attempt)
    monkeypatch.setattr(gatt, "_CONNECT_DEBOUNCE_SECONDS", 0)
    model = "eufy T9140"
    entry = add_scale(hass, model)
    await setup_scale(hass, entry)
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(advertisement(model, connectable=True, age=4))
    await hass.async_block_till_done()
    assert attempt.await_count == 1
    assert len(scheduled) == 1
    poll = scheduled[0]
    poll(dt_util.utcnow())
    await hass.async_block_till_done()
    assert attempt.await_count == 1
    receive(advertisement(model, connectable=True, age=1))
    await hass.async_block_till_done()
    assert entry.runtime_data.diagnostics.advertisements_seen == 1
    poll(dt_util.utcnow())
    await hass.async_block_till_done()
    assert attempt.await_count == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    cancel.assert_called_once()


async def test_diagnostics_after_unload_preserve_privacy(hass):
    from custom_components.eufy_smart_scale_ble.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = add_scale(hass, options={"protocol_capture": True})
    await setup_scale(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    diagnostic = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostic["model"] == "T9150"
    assert diagnostic["state"] == "not_loaded"
    assert diagnostic["runtime"] is None
    assert ADDRESS not in str(diagnostic)
    assert "protocol_capture" not in str(diagnostic)


async def test_weight_only_result_survives_reload_with_an_older_pair(hass):
    entry = add_scale(hass)
    await setup_scale(hass, entry)
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(advertisement(P3, p3_final(40, 6000)))
    receive(
        advertisement(
            P3, build_p3_packet(sequence=41, status=0x05, weight_hundredths=8000)
        )
    )
    await hass.async_block_till_done()
    weight_id = "sensor.eufy_smart_scale_p3_weight"
    stamp_id = "sensor.eufy_smart_scale_p3_last_measurement"
    stamp = hass.states.get(stamp_id).state
    assert float(hass.states.get(weight_id).state) == 80.0
    bluetooth.async_clear_advertisement_history(hass, ADDRESS)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.composition.measurement.weight_kg == 60.0
    assert float(hass.states.get(weight_id).state) == 80.0
    assert hass.states.get(stamp_id).state == stamp
    receive(
        advertisement(
            P3, build_p3_packet(sequence=42, status=0x01, weight_hundredths=8100)
        )
    )
    assert float(hass.states.get(weight_id).state) == 80.0
    receive(
        advertisement(
            P3, build_p3_packet(sequence=43, status=0x05, weight_hundredths=8100)
        )
    )
    assert float(hass.states.get(weight_id).state) == 81.0


async def test_live_packets_skip_unchanged_entities(hass):
    from homeassistant.core import callback
    from homeassistant.helpers.event import (
        async_track_state_change_event,
        async_track_state_report_event,
    )

    entry = add_scale(hass)
    await setup_scale(hass, entry)
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(advertisement(P3, p3_final(10, 7000)))
    await hass.async_block_till_done()
    ids = [state.entity_id for state in hass.states.async_all("sensor")]
    changed = []
    unchanged = []

    @callback
    def report(event):
        unchanged.append(event.data["entity_id"])

    @callback
    def change(event):
        changed.append(event.data["entity_id"])

    unsubscribe = async_track_state_report_event(hass, ids, report)
    remove = async_track_state_change_event(hass, ids, change)
    try:
        for i in range(3):
            receive(
                advertisement(
                    P3,
                    build_p3_packet(
                        sequence=11 + i, status=0x01, weight_hundredths=7150 + i
                    ),
                )
            )
        await hass.async_block_till_done()
        assert changed.count("sensor.eufy_smart_scale_p3_real_time_weight") == 3
        assert changed.count("sensor.eufy_smart_scale_p3_packet_status") == 3
        assert not unchanged
    finally:
        unsubscribe()
        remove()


async def test_saved_pair_only_calculates_with_an_explicit_profile(hass):
    entry = add_scale(hass)
    await setup_scale(hass, entry)
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(advertisement(P3, p3_final(8, 8100)))
    await hass.async_block_till_done()
    saved = await async_load_measurement(hass, entry.entry_id)
    bmi = "sensor.eufy_smart_scale_p3_bmi"
    options = hass.config_entries.options

    async def change(values):
        start = await options.async_init(entry.entry_id)
        result = await options.async_configure(start["flow_id"], user_input=values)
        await hass.async_block_till_done()
        return result

    await change({"protocol_capture": True})
    assert hass.states.get(bmi).state == "unavailable"
    profile = await change({"profile_action": "configure"})
    await options.async_configure(
        profile["flow_id"], user_input={"sex": "male", "height_cm": 180, "age": 35}
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(bmi).state) == 25.0
    await change({"profile_action": "remove"})
    assert hass.states.get(bmi).state == "unavailable"
    assert await async_load_measurement(hass, entry.entry_id) == saved
