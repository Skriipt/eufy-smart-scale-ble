"""Eufy Smart Scale BLE integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .bluetooth import AdvertisementParser, create_advertisement_parser
from .body_composition import BodyMeasurement, profile_from_mapping
from .composition_manager import BodyCompositionManager
from .const import (
    CONF_EXPERIMENTAL_IMPEDANCE,
    CONF_EXTENDED_METRICS,
    CONF_PROTOCOL_CAPTURE,
    DOMAIN,
)
from .device import EufyScaleDevice, WeighingSession
from .diagnostics import RuntimeDiagnostics
from .gatt import EufyGattSession, GattHistory
from .model_registry import (
    Capability,
    SupportLevel,
    TransportMode,
    capability_enabled,
    get_model,
)
from .models import EufyScaleRuntimeData, ScaleState
from .protocol_capture import ProtocolCapture
from .protocols.base import MeasurementEvent
from .storage import (
    async_load_measurement,
    async_remove_measurement,
    async_save_measurement,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
_PAIRING_WINDOW = timedelta(seconds=30)


@dataclass(slots=True)
class _EntryContext:
    """Keep ordering and write coordination across reloads, without raw frames."""

    parser: AdvertisementParser | None
    session: WeighingSession = field(default_factory=WeighingSession)
    history: GattHistory = field(default_factory=GattHistory)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    removed: bool = False


def _contexts(hass: HomeAssistant) -> dict[str, _EntryContext]:
    from homeassistant.util.hass_dict import HassEntryKey

    return hass.data.setdefault(HassEntryKey[_EntryContext](DOMAIN), {})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one Eufy scale."""
    from homeassistant.components import bluetooth as ha_bluetooth
    from homeassistant.components.bluetooth.match import (
        ADDRESS,
        CONNECTABLE,
        BluetoothCallbackMatcher,
    )
    from homeassistant.const import CONF_MODEL, EVENT_HOMEASSISTANT_STOP, Platform
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.util import dt as dt_util

    address = entry.unique_id
    model_id = entry.data.get(CONF_MODEL)
    model = get_model(model_id) if isinstance(model_id, str) else None
    if address is None or model is None:
        _LOGGER.error("Eufy scale config entry has no valid Bluetooth address/model")
        return False

    contexts = _contexts(hass)
    first_setup = entry.entry_id not in contexts
    if first_setup:
        contexts[entry.entry_id] = _EntryContext(create_advertisement_parser(model))
    context = contexts[entry.entry_id]
    restored_measurement: BodyMeasurement | None = None
    if (
        model.capability(Capability.BODY_COMPOSITION).level
        is not SupportLevel.UNSUPPORTED
    ):
        try:
            async with context.lock:
                restored_measurement = await async_load_measurement(
                    hass, entry.entry_id
                )
        except Exception as err:
            _LOGGER.warning(
                "Unable to restore the latest Eufy scale measurement: %s",
                type(err).__name__,
            )

    composition_enabled = capability_enabled(
        model, Capability.BODY_COMPOSITION, entry.options
    )
    composition = BodyCompositionManager(
        profile=profile_from_mapping(entry.options) if composition_enabled else None,
        measurement=restored_measurement,
    )
    if not capability_enabled(model, Capability.IMPEDANCE, entry.options):
        context.session.clear()
    device = EufyScaleDevice(
        now=dt_util.utcnow,
        restored_measurement=restored_measurement,
        session=context.session,
    )
    diagnostics = RuntimeDiagnostics()
    capture = ProtocolCapture(enabled=bool(entry.options.get(CONF_PROTOCOL_CAPTURE)))
    runtime = EufyScaleRuntimeData(
        address=address,
        model=model,
        device=device,
        composition=composition,
        diagnostics=diagnostics,
        capture=capture,
    )
    entry.runtime_data = runtime
    entry.async_on_unload(capture.clear)

    async def _async_persist(measurement: BodyMeasurement) -> None:
        try:
            async with context.lock:
                if not context.removed:
                    await async_save_measurement(hass, entry.entry_id, measurement)
        except Exception as err:
            _LOGGER.warning(
                "Unable to store the latest Eufy scale measurement: %s",
                type(err).__name__,
            )

    def _update_composition(state: ScaleState) -> None:
        measurement = state.body_measurement
        if measurement is None or not composition.update_measurement(measurement):
            return
        entry.async_create_task(hass, _async_persist(measurement))

    entry.async_on_unload(device.register_callback(_update_composition))

    def _process_event(event: MeasurementEvent) -> None:
        diagnostics.record_event(event)
        device.process_event(event)

    parser = context.parser
    needs_gatt = model.transport is TransportMode.GATT or (
        model.transport is TransportMode.ADVERTISEMENT_WITH_OPTIONAL_GATT
        and bool(entry.options.get(CONF_EXTENDED_METRICS))
    )
    if needs_gatt:
        gatt = EufyGattSession(
            hass,
            address,
            model,
            _process_event,
            capture=capture,
            history=context.history,
            allow_experimental_impedance=bool(
                entry.options.get(CONF_EXPERIMENTAL_IMPEDANCE)
            ),
            on_connect=lambda: setattr(
                diagnostics, "gatt_connections", diagnostics.gatt_connections + 1
            ),
            on_failure=lambda: setattr(
                diagnostics, "gatt_failures", diagnostics.gatt_failures + 1
            ),
        )
        runtime.gatt = gatt

        @callback
        def _check_gatt_presence(_now: datetime) -> None:
            # HA updates this history even when an identical payload suppresses
            # the normal callback. Do not feed cached measurements to the parser.
            if info := ha_bluetooth.async_last_service_info(hass, address, True):
                gatt.observe_advertisement(info, ha_bluetooth.MONOTONIC_TIME())

        entry.async_on_unload(
            async_track_time_interval(
                hass,
                _check_gatt_presence,
                timedelta(seconds=2),
                name="Eufy scale GATT presence",
                cancel_on_shutdown=True,
            )
        )

        async def _async_stop_gatt(_event: Any = None) -> None:
            await gatt.async_stop()

        entry.async_on_unload(_async_stop_gatt)
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop_gatt)
        )

    logged_errors: set[type[BaseException]] = set()

    def _update_ble(service_info: Any, _change: Any) -> None:
        try:
            if service_info.address != address or (
                service_info.name and service_info.name not in {address, model.model_id}
            ):
                return
            manufacturer_data = service_info.manufacturer_data
            diagnostics.record_advertisement(manufacturer_data)
            for raw in manufacturer_data.values():
                capture.add(raw)
            if parser is not None:
                for event in parser.parse(manufacturer_data):
                    _process_event(event)
            if runtime.gatt is not None:
                runtime.gatt.observe_advertisement(
                    service_info, ha_bluetooth.MONOTONIC_TIME()
                )
        except Exception as err:
            signature = type(err)
            if signature not in logged_errors:
                logged_errors.add(signature)
                _LOGGER.warning(
                    "Unable to process Eufy scale Bluetooth data: %s",
                    signature.__name__,
                )

    entry.async_on_unload(
        ha_bluetooth.async_register_callback(
            hass,
            _update_ble,
            BluetoothCallbackMatcher(
                {ADDRESS: address, CONNECTABLE: model.transport is TransportMode.GATT}
            ),
            ha_bluetooth.BluetoothScanningMode.ACTIVE,
            replay=ha_bluetooth.BluetoothCallbackReplay.DISABLED,
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    # Only a newly paired scale can supply an initial reading from discovery.
    # A cached result on reload/restart must never supersede restored sensors.
    if (
        first_setup
        and restored_measurement is None
        and timedelta() <= dt_util.utcnow() - entry.created_at <= _PAIRING_WINDOW
        and (
            service_info := ha_bluetooth.async_last_service_info(
                hass, address, model.transport is TransportMode.GATT
            )
        )
        and -1
        <= ha_bluetooth.MONOTONIC_TIME() - service_info.time
        <= _PAIRING_WINDOW.total_seconds()
    ):
        _update_ble(service_info, None)

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from homeassistant.const import Platform

    return await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR])


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the private measurement store along with the config entry."""
    contexts = _contexts(hass)
    if (context := contexts.get(entry.entry_id)) is None:
        await async_remove_measurement(hass, entry.entry_id)
        return
    # HA can finish unloading while a slow executor write is still running.
    # Reject queued saves and let the existing writer finish before deleting.
    context.removed = True
    async with context.lock:
        await async_remove_measurement(hass, entry.entry_id)
    contexts.pop(entry.entry_id, None)
