"""Config-flow coverage for all supported scale model IDs."""

from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.bluetooth import BluetoothServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eufy_smart_scale_ble.const import (
    CONF_AGE,
    CONF_EXPERIMENTAL_COMPOSITION,
    CONF_HEIGHT_CM,
    CONF_PROFILE_MODE,
    CONF_SEX,
    DOMAIN,
)
from custom_components.eufy_smart_scale_ble.model_registry import SUPPORTED_MODELS

ADDRESS = ":".join(("02", "00", "00", "00", "00", "01"))


def info(model: str, address: str = ADDRESS) -> BluetoothServiceInfo:
    return BluetoothServiceInfo(
        name=model,
        address=address,
        rssi=-55,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        source="local",
    )


@pytest.mark.parametrize("model_id", SUPPORTED_MODELS)
async def test_bluetooth_discovery_supports_all_models(
    hass: HomeAssistant, model_id: str
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=info(model_id),
    )
    assert result["type"] is FlowResultType.FORM
    with patch(
        "custom_components.eufy_smart_scale_ble.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"model": model_id}
    assert result["title"] == SUPPORTED_MODELS[model_id].display_name


async def test_unknown_scale_aborts(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=info("eufy T9999"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_manual_flow_lists_supported_models_only(hass: HomeAssistant) -> None:
    supported = info("eufy T9149")
    unsupported = info("other scale", ":".join(("02", "00", "00", "00", "00", "02")))
    with (
        patch(
            "custom_components.eufy_smart_scale_ble.config_flow.async_discovered_service_info",
            return_value=[supported, unsupported],
        ),
        patch(
            "custom_components.eufy_smart_scale_ble.config_flow.bluetooth.async_request_active_scan"
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    with patch(
        "custom_components.eufy_smart_scale_ble.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"address": ADDRESS}
        )
    assert result["data"] == {"model": "eufy T9149"}


async def test_p3_options_keep_profile_without_experimental_toggle(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={"model": "eufy T9150"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    values = result["data_schema"]({})
    assert CONF_SEX not in values
    assert CONF_EXPERIMENTAL_COMPOSITION not in values
    await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"protocol_capture": True}
    )
    assert dict(entry.options) == {"protocol_capture": True}


async def test_c20_options_offer_experimental_composition(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={"model": "eufy T9130"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    values = result["data_schema"]({})
    assert values[CONF_EXPERIMENTAL_COMPOSITION] is False
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={**values, CONF_EXPERIMENTAL_COMPOSITION: True}
    )
    assert result["step_id"] == "profile"
    user_input = {
        CONF_SEX: "male",
        CONF_HEIGHT_CM: 180,
        CONF_AGE: 35,
        CONF_PROFILE_MODE: "normal",
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=user_input
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_EXPERIMENTAL_COMPOSITION] is True
    assert entry.options[CONF_HEIGHT_CM] == 180


async def test_existing_entry_model_cannot_change_via_new_discovery(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={"model": "eufy T9150"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=info("eufy T9130"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["model"] == "eufy T9150"


async def test_profile_requires_explicit_input_and_can_be_removed(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={"model": "eufy T9150"}
    )
    entry.add_to_hass(hass)
    options = hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    profile = await options.async_configure(
        flow["flow_id"], user_input={"profile_action": "configure"}
    )
    assert profile["step_id"] == "profile"
    import voluptuous as vol

    with pytest.raises(vol.Invalid):
        profile["data_schema"]({})
    values = {
        CONF_AGE: 35,
        CONF_SEX: "female",
        CONF_HEIGHT_CM: 170,
        CONF_PROFILE_MODE: "normal",
    }
    await options.async_configure(profile["flow_id"], user_input=values)
    assert dict(entry.options) == {"protocol_capture": False, **values}
    flow = await options.async_init(entry.entry_id)
    await options.async_configure(
        flow["flow_id"], user_input={"protocol_capture": True}
    )
    assert dict(entry.options) == {"protocol_capture": True, **values}
    flow = await options.async_init(entry.entry_id)
    await options.async_configure(
        flow["flow_id"], user_input={"profile_action": "remove"}
    )
    assert dict(entry.options) == {"protocol_capture": True}


@pytest.mark.parametrize("model_id", ["eufy T9120", "eufy T9140"])
async def test_manual_setup_requires_a_connectable_route_for_gatt(hass, model_id):
    with (
        patch(
            "custom_components.eufy_smart_scale_ble.config_flow.async_discovered_service_info",
            return_value=[info(model_id)],
        ),
        patch("homeassistant.components.bluetooth.async_request_active_scan"),
        patch(
            "homeassistant.components.bluetooth.async_address_present",
            return_value=False,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "no_connectable_adapter"


@pytest.mark.parametrize(
    ("model_id", "required"),
    [
        ("eufy T9140", "experimental_impedance"),
        ("eufy T9146", "extended_metrics"),
        ("eufy T9147", "extended_metrics"),
    ],
)
async def test_profile_requires_the_correct_impedance_option(hass, model_id, required):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"model": model_id})
    entry.add_to_hass(hass)
    manager = hass.config_entries.options
    flow = await manager.async_init(entry.entry_id)
    request = {CONF_EXPERIMENTAL_COMPOSITION: True, "profile_action": "configure"}
    result = await manager.async_configure(flow["flow_id"], user_input=request)
    assert result["errors"] == {CONF_EXPERIMENTAL_COMPOSITION: "impedance_required"}
    assert not entry.options
    result = await manager.async_configure(
        flow["flow_id"], user_input={**request, required: True}
    )
    assert result["step_id"] == "profile"
    await manager.async_configure(
        flow["flow_id"],
        user_input={CONF_SEX: "male", CONF_HEIGHT_CM: 180, CONF_AGE: 35},
    )
    assert entry.options[required] and entry.options[CONF_EXPERIMENTAL_COMPOSITION]
    flow = await manager.async_init(entry.entry_id)
    await manager.async_configure(
        flow["flow_id"], user_input={"profile_action": "remove"}
    )
    assert not entry.options[CONF_EXPERIMENTAL_COMPOSITION]
    assert entry.options[required] is True
    assert CONF_SEX not in entry.options


@pytest.mark.parametrize("model_id", ["eufy T9148", "eufy T9149"])
async def test_passive_p2_settings_do_not_offer_an_unused_profile(hass, model_id):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"model": model_id})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["data_schema"]({}) == {"protocol_capture": False}


async def test_manual_gatt_setup_rechecks_route_before_saving(hass):
    with (
        patch(
            "custom_components.eufy_smart_scale_ble.config_flow.async_discovered_service_info",
            return_value=[info("eufy T9140")],
        ),
        patch("homeassistant.components.bluetooth.async_request_active_scan"),
        patch(
            "homeassistant.components.bluetooth.async_address_present",
            side_effect=[True, False],
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"address": ADDRESS}
        )
        assert result["reason"] == "no_connectable_adapter"
