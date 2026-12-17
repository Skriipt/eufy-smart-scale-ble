"""Run a hardware-free compatibility check against an installed HA Core release."""

from __future__ import annotations

import asyncio
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_USER, ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.eufy_smart_scale_ble import (
    async_remove_entry,
    async_setup_entry,
    config_flow,
    sensor,
)
from custom_components.eufy_smart_scale_ble.const import DOMAIN
from custom_components.eufy_smart_scale_ble.storage import async_load_measurement
from tests.fixtures.builders import build_p3_packet


async def check(directory: str) -> None:
    """Use Core's entry, task and storage APIs without loading the pytest plugin."""
    hass = HomeAssistant(directory)
    hass.config_entries = ConfigEntries(hass, {})
    entry = ConfigEntry(
        domain=DOMAIN,
        title="Synthetic scale",
        data={"model": "eufy T9150"},
        unique_id="synthetic-address",
        version=config_flow.EufySmartScaleBLEConfigFlow.VERSION,
        minor_version=1,
        options={},
        source=SOURCE_USER,
        subentries_data=None,
        discovery_keys=MappingProxyType({}),
    )
    try:
        with (
            patch.object(
                bluetooth, "async_register_callback", autospec=True
            ) as register,
            patch.object(bluetooth, "async_last_service_info", return_value=None),
            patch.object(
                hass.config_entries, "async_forward_entry_setups", new=AsyncMock()
            ),
        ):
            assert await async_setup_entry(hass, entry)
        entities = []
        await sensor.async_setup_entry(hass, entry, entities.extend)
        assert any(entity.entity_description.key == "weight" for entity in entities)
        packet = build_p3_packet(
            sequence=1, status=0xE5, weight_hundredths=7000, impedance_tenths=5000
        )
        info = bluetooth.BluetoothServiceInfo(
            address=entry.unique_id,
            name=entry.data["model"],
            manufacturer_data={1: packet},
            service_data={},
            service_uuids=[],
            rssi=-50,
            source="synthetic",
        )
        register.call_args.args[1](info, bluetooth.BluetoothChange.ADVERTISEMENT)
        await hass.async_block_till_done()
        pair = await async_load_measurement(hass, entry.entry_id)
        assert pair is not None and (pair.weight_kg, pair.impedance_ohm) == (
            70.0,
            500.0,
        )
        await async_remove_entry(hass, entry)
        assert await async_load_measurement(hass, entry.entry_id) is None
    finally:
        await hass.async_stop(force=True)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(check(directory))
