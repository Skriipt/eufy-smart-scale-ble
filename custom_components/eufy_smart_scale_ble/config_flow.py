"""Config and options flows for Eufy Smart Scale BLE."""

from __future__ import annotations

from typing import Any, override

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_MODEL
from homeassistant.core import callback
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .body_composition import (
    MAX_AGE,
    MAX_HEIGHT_CM,
    MIN_AGE,
    MIN_HEIGHT_CM,
    ProfileMode,
    Sex,
    profile_from_mapping,
)
from .const import (
    CONF_AGE,
    CONF_EXPERIMENTAL_COMPOSITION,
    CONF_EXPERIMENTAL_IMPEDANCE,
    CONF_EXTENDED_METRICS,
    CONF_HEIGHT_CM,
    CONF_PROFILE_MODE,
    CONF_PROTOCOL_CAPTURE,
    CONF_SEX,
    DOMAIN,
    PROFILE_FIELDS,
)
from .model_registry import (
    Capability,
    SupportLevel,
    TransportMode,
    capability_enabled,
    get_model,
)

PROFILE_ACTION = "profile_action"

SEX_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[value.value for value in Sex], translation_key=CONF_SEX
    )
)
PROFILE_MODE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[value.value for value in ProfileMode],
        translation_key=CONF_PROFILE_MODE,
    )
)


def _options_schema(model_id: str, options: dict[str, Any]) -> vol.Schema:
    model = get_model(model_id)
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_PROTOCOL_CAPTURE,
            default=bool(options.get(CONF_PROTOCOL_CAPTURE, False)),
        ): bool,
    }
    if model is None:
        return vol.Schema(fields)
    if model.transport is TransportMode.ADVERTISEMENT_WITH_OPTIONAL_GATT:
        fields[
            vol.Optional(
                CONF_EXTENDED_METRICS,
                default=bool(options.get(CONF_EXTENDED_METRICS, False)),
            )
        ] = bool
    if model.capability(Capability.IMPEDANCE).level is SupportLevel.EXPERIMENTAL:
        fields[
            vol.Optional(
                CONF_EXPERIMENTAL_IMPEDANCE,
                default=bool(options.get(CONF_EXPERIMENTAL_IMPEDANCE, False)),
            )
        ] = bool
    composition = model.capability(Capability.BODY_COMPOSITION)
    if composition.level is not SupportLevel.UNSUPPORTED:
        if not composition.enabled_by_default:
            fields[
                vol.Optional(
                    CONF_EXPERIMENTAL_COMPOSITION,
                    default=bool(options.get(CONF_EXPERIMENTAL_COMPOSITION, False)),
                )
            ] = bool
        actions = (
            ["keep", "configure", "remove"]
            if profile_from_mapping(options) is not None
            else ["none", "configure"]
        )
        fields[
            vol.Optional(
                PROFILE_ACTION, default=options.get(PROFILE_ACTION, actions[0])
            )
        ] = SelectSelector(
            SelectSelectorConfig(options=actions, translation_key=PROFILE_ACTION)
        )
    return vol.Schema(fields)


class EufySmartScaleBLEConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovery_model: str | None = None
        self._discovered_devices: dict[str, str] = {}
        self._discovered_models: dict[str, str] = {}

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: Any) -> EufyScaleOptionsFlow:
        return EufyScaleOptionsFlow()

    @override
    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        model = get_model(discovery_info.name)
        if model is None:
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery_info = discovery_info
        self._discovery_model = model.model_id
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        model = get_model(self._discovery_model or "")
        if self._discovery_info is None or model is None:
            return self.async_abort(reason="not_supported")
        if user_input is not None:
            return self.async_create_entry(
                title=model.display_name, data={CONF_MODEL: model.model_id}
            )
        self._set_confirm_only()
        placeholders = {"name": model.display_name}
        self.context["title_placeholders"] = placeholders
        return self.async_show_form(
            step_id="bluetooth_confirm", description_placeholders=placeholders
        )

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            model = get_model(self._discovered_models.get(address, ""))
            if model is None:
                return self.async_abort(reason="not_supported")
            if (
                model.transport is TransportMode.GATT
                and not bluetooth.async_address_present(
                    self.hass, address, connectable=True
                )
            ):
                return self.async_abort(reason="no_connectable_adapter")
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=model.display_name, data={CONF_MODEL: model.model_id}
            )

        await bluetooth.async_request_active_scan(self.hass)
        current_ids = self._async_current_ids(include_ignore=False)
        passive_only = False
        for discovery_info in async_discovered_service_info(self.hass, False):
            model = get_model(discovery_info.name)
            if model is None:
                continue
            address = discovery_info.address
            if address in current_ids or address in self._discovered_devices:
                continue
            # A second adapter can be connectable even if the strongest is passive.
            if (
                model.transport is TransportMode.GATT
                and not bluetooth.async_address_present(
                    self.hass, address, connectable=True
                )
            ):
                passive_only = True
                continue
            self._discovered_devices[address] = f"{model.display_name} ({address})"
            self._discovered_models[address] = model.model_id
        if not self._discovered_devices:
            return self.async_abort(
                reason="no_connectable_adapter" if passive_only else "no_devices_found"
            )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(self._discovered_devices)}
            ),
        )


class EufyScaleOptionsFlow(OptionsFlow):
    """Keep device settings separate from an explicitly configured profile."""

    _pending: dict[str, Any]

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        model_id = self.config_entry.data.get(CONF_MODEL, "")
        model = get_model(model_id)
        options = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            values = dict(user_input)
            action = values.pop(PROFILE_ACTION, "none")
            if action == "remove":
                if CONF_EXPERIMENTAL_COMPOSITION in values:
                    values[CONF_EXPERIMENTAL_COMPOSITION] = False
                return self.async_create_entry(data=values)
            requested = values.get(CONF_EXPERIMENTAL_COMPOSITION, False)
            if (
                requested
                and model
                and not capability_enabled(model, Capability.IMPEDANCE, values)
            ):
                errors[CONF_EXPERIMENTAL_COMPOSITION] = "impedance_required"
                options.update(values)
                options[PROFILE_ACTION] = action
            elif action == "configure" or (requested and action == "none"):
                self._pending = values
                return await self.async_step_profile()
            else:
                if action == "keep":
                    values.update({key: options[key] for key in PROFILE_FIELDS})
                return self.async_create_entry(data=values)
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(str(model_id), options),
            errors=errors,
        )

    async def async_step_profile(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self._pending, **user_input})
        schema = vol.Schema(
            {
                vol.Required(CONF_SEX): SEX_SELECTOR,
                vol.Required(CONF_HEIGHT_CM): vol.All(
                    int, vol.Range(min=MIN_HEIGHT_CM, max=MAX_HEIGHT_CM)
                ),
                vol.Required(CONF_AGE): vol.All(
                    int, vol.Range(min=MIN_AGE, max=MAX_AGE)
                ),
                vol.Required(
                    CONF_PROFILE_MODE,
                    default=self.config_entry.options.get(
                        CONF_PROFILE_MODE, ProfileMode.NORMAL.value
                    ),
                ): PROFILE_MODE_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="profile",
            data_schema=self.add_suggested_values_to_schema(
                schema, dict(self.config_entry.options)
            ),
        )
