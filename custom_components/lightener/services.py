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
ATTR_ADD_ENTITIES = "add_entities"
ATTR_REMOVE_ENTITIES = "remove_entities"

COLOR_KEYS = (ATTR_HUE, ATTR_SATURATION)

_LIGHT_LIST_SCHEMA = vol.All(cv.ensure_list, cv.entities_domain("light"), vol.Unique())

_SET_ENTITY_CONFIG_BASE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_BRIGHTNESS): vol.Schema({cv.string: cv.string}),
        vol.Optional(ATTR_HUE): vol.All(vol.Coerce(float), vol.Range(min=0, max=360)),
        vol.Optional(ATTR_SATURATION): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=100)
        ),
        vol.Optional(ATTR_CLEAR_COLOR, default=False): cv.boolean,
        vol.Optional(ATTR_ADD_ENTITIES): _LIGHT_LIST_SCHEMA,
        vol.Optional(ATTR_REMOVE_ENTITIES): _LIGHT_LIST_SCHEMA,
    }
)


def _check_changes(data: dict[str, Any]) -> dict[str, Any]:
    """Check the combination of fields and that the call changes something."""

    has_hue = ATTR_HUE in data
    has_saturation = ATTR_SATURATION in data
    clear_color = data[ATTR_CLEAR_COLOR]
    entity_id = data.get(ATTR_ENTITY_ID)
    add_entities = data.get(ATTR_ADD_ENTITIES, [])
    remove_entities = data.get(ATTR_REMOVE_ENTITIES, [])

    if has_hue != has_saturation:
        raise vol.Invalid("hue and saturation must be given together")
    if clear_color and has_hue:
        raise vol.Invalid("clear_color cannot be combined with hue and saturation")

    has_color = has_hue or clear_color
    has_brightness = ATTR_BRIGHTNESS in data
    if not (has_color or has_brightness or add_entities or remove_entities):
        raise vol.Invalid(
            "nothing to change: give brightness, hue and saturation, clear_color, "
            "add_entities or remove_entities"
        )
    if has_color and entity_id is None:
        raise vol.Invalid("hue, saturation and clear_color need entity_id")
    if has_brightness and entity_id is None and not add_entities:
        raise vol.Invalid("brightness needs entity_id or add_entities")

    overlap = sorted(set(add_entities) & set(remove_entities))
    if overlap:
        raise vol.Invalid(
            f"entities cannot be in both add_entities and remove_entities: {overlap}"
        )
    if entity_id is not None and entity_id in remove_entities:
        raise vol.Invalid("entity_id cannot also be in remove_entities")

    return data


SET_ENTITY_CONFIG_SCHEMA = vol.All(_SET_ENTITY_CONFIG_BASE_SCHEMA, _check_changes)


def _resolve_entry(
    hass: HomeAssistant, entry_id: str | None, entity_id: str | None
) -> ConfigEntry:
    """Return the Lightener config entry to change.

    That is the entry with entry_id. Without it, the entry controlling entity_id,
    or the only Lightener entry when there is no entity_id.
    """

    if entry_id is not None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                f"No Lightener config entry with id {entry_id}"
            )
        return entry

    if entity_id is None:
        entries = hass.config_entries.async_entries(DOMAIN)
        if len(entries) == 1:
            return entries[0]
        if not entries:
            raise ServiceValidationError("No Lightener config entry found")
        raise ServiceValidationError("Several Lightener config entries; pass entry_id")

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
    """Change the controlled lights of a Lightener entry and their settings."""

    entity_id: str | None = call.data.get(ATTR_ENTITY_ID)
    add_entities: list[str] = call.data.get(ATTR_ADD_ENTITIES, [])
    remove_entities: list[str] = call.data.get(ATTR_REMOVE_ENTITIES, [])

    # A light being added is not controlled yet, so it cannot identify the entry.
    lookup_entity = None if entity_id in add_entities else entity_id
    entry = _resolve_entry(hass, call.data.get(ATTR_ENTRY_ID), lookup_entity)

    entities = dict(entry.data.get(CONF_ENTITIES) or {})

    # Check everything before changing anything, so a rejected call writes nothing.
    for entity in remove_entities:
        if entity not in entities:
            raise ServiceValidationError(
                f"{entity} is not controlled by Lightener config entry {entry.entry_id}"
            )
    for entity in add_entities:
        if entity in entities:
            raise ServiceValidationError(
                f"{entity} is already controlled by Lightener config entry {entry.entry_id}"
            )

    changed: list[str] = []
    brightness = (
        dict(call.data[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in call.data else None
    )

    for entity in remove_entities:
        del entities[entity]
        changed.append(f"removed {entity}")

    # Added lights start with the given brightness curve, or with no settings.
    for entity in add_entities:
        entities[entity] = (
            {} if brightness is None else {ATTR_BRIGHTNESS: dict(brightness)}
        )
        changed.append(f"added {entity}")

    if entity_id is not None:
        if entity_id not in entities:
            raise ServiceValidationError(
                f"{entity_id} is not controlled by Lightener config entry {entry.entry_id}"
            )

        entity_config = dict(entities[entity_id])

        if brightness is not None:
            entity_config[ATTR_BRIGHTNESS] = brightness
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
        _LOGGER.info("No change to Lightener entry %s", entry.entry_id)
        return

    _LOGGER.info(
        "Updated Lightener entry %s, changed: %s",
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
