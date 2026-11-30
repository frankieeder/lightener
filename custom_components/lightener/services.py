"""Services for the Lightener integration."""

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITIES
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_SET_ENTITY_CONFIG = "set_entity_config"

ATTR_ENTRY_ID = "entry_id"
ATTR_ENTITY_ID = "entity_id"
ATTR_BRIGHTNESS = "brightness"
ATTR_HUE = "hue"
ATTR_SATURATION = "saturation"
ATTR_CLEAR_COLOR = "clear_color"

COLOR_KEYS = (ATTR_HUE, ATTR_SATURATION)

_SET_ENTITY_CONFIG_BASE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_BRIGHTNESS): vol.Schema({cv.string: cv.string}),
        vol.Optional(ATTR_HUE): vol.All(vol.Coerce(float), vol.Range(min=0, max=360)),
        vol.Optional(ATTR_SATURATION): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=100)
        ),
        vol.Optional(ATTR_CLEAR_COLOR, default=False): cv.boolean,
    }
)


def _check_color_and_changes(data: dict[str, Any]) -> dict[str, Any]:
    """Check that hue and saturation are paired and that the call changes something."""

    has_hue = ATTR_HUE in data
    has_saturation = ATTR_SATURATION in data
    clear_color = data[ATTR_CLEAR_COLOR]

    if has_hue != has_saturation:
        raise vol.Invalid("hue and saturation must be given together")
    if clear_color and has_hue:
        raise vol.Invalid("clear_color cannot be combined with hue and saturation")
    if not (ATTR_BRIGHTNESS in data or has_hue or clear_color):
        raise vol.Invalid(
            "nothing to change: give brightness, hue and saturation, or clear_color"
        )

    return data


SET_ENTITY_CONFIG_SCHEMA = vol.All(
    _SET_ENTITY_CONFIG_BASE_SCHEMA, _check_color_and_changes
)


def _resolve_entry(
    hass: HomeAssistant, entry_id: str | None, entity_id: str
) -> ConfigEntry:
    """Return the Lightener config entry to change for the given entity."""

    if entry_id is not None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                f"No Lightener config entry with id {entry_id}"
            )
        return entry

    candidates = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entity_id in (entry.data.get(CONF_ENTITIES) or {})
    ]
    if not candidates:
        raise ServiceValidationError(
            f"{entity_id} is not controlled by any Lightener config entry"
        )
    if len(candidates) > 1:
        raise ServiceValidationError(
            f"{entity_id} is controlled by several Lightener config entries; pass entry_id"
        )
    return candidates[0]


async def _async_set_entity_config(hass: HomeAssistant, call: ServiceCall) -> None:
    """Replace a controlled light's brightness curve and/or hue and saturation."""

    entity_id: str = call.data[ATTR_ENTITY_ID]
    entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID), entity_id)

    entities = dict(entry.data.get(CONF_ENTITIES) or {})
    if entity_id not in entities:
        raise ServiceValidationError(
            f"{entity_id} is not controlled by Lightener config entry {entry.entry_id}"
        )

    entity_config = dict(entities[entity_id])
    changed: list[str] = []

    if ATTR_BRIGHTNESS in call.data:
        entity_config["brightness"] = dict(call.data[ATTR_BRIGHTNESS])
        changed.append(ATTR_BRIGHTNESS)

    if call.data[ATTR_CLEAR_COLOR]:
        for key in COLOR_KEYS:
            if entity_config.pop(key, None) is not None:
                changed.append(key)
    elif ATTR_HUE in call.data:
        entity_config[ATTR_HUE] = call.data[ATTR_HUE]
        entity_config[ATTR_SATURATION] = call.data[ATTR_SATURATION]
        changed.extend(COLOR_KEYS)

    entities[entity_id] = entity_config
    new_data = {**entry.data, CONF_ENTITIES: entities}

    if not hass.config_entries.async_update_entry(entry, data=new_data):
        _LOGGER.info(
            "No change to %s; its settings already match the request", entity_id
        )
        return

    _LOGGER.info(
        "Updated %s in Lightener entry %s, changed: %s",
        entity_id,
        entry.entry_id,
        ", ".join(changed) or "nothing",
    )

    # The entities are built from the entry data at setup, so reload to apply the change.
    await hass.config_entries.async_reload(entry.entry_id)


def async_register_services(hass: HomeAssistant) -> None:
    """Register the Lightener services."""

    async def handle_set_entity_config(call: ServiceCall) -> None:
        await _async_set_entity_config(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_ENTITY_CONFIG,
        handle_set_entity_config,
        schema=SET_ENTITY_CONFIG_SCHEMA,
    )
