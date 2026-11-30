"""Tests for the Lightener services."""

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lightener.config_flow import LightenerConfigFlow
from custom_components.lightener.const import DOMAIN
from custom_components.lightener.services import SERVICE_SET_ENTITY_CONFIG


async def _setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up a Lightener entry controlling two lights."""

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=LightenerConfigFlow.VERSION,
        title="Living Room",
        data={
            "friendly_name": "Living Room",
            "entities": {
                "light.test1": {"brightness": {"33": "1", "100": "30"}},
                "light.test2": {
                    "brightness": {"50": "10"},
                    "hue": 120,
                    "saturation": 50,
                },
            },
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _call(hass: HomeAssistant, **data) -> None:
    """Call the set_entity_config service."""

    await hass.services.async_call(
        DOMAIN, SERVICE_SET_ENTITY_CONFIG, data, blocking=True
    )
    await hass.async_block_till_done()


async def test_set_brightness_only_keeps_other_keys_and_entities(hass: HomeAssistant):
    """Replacing the brightness curve keeps color and the other entities as they were."""

    entry = await _setup_entry(hass)
    other_before = dict(entry.data["entities"]["light.test2"])

    await _call(
        hass,
        entry_id=entry.entry_id,
        entity_id="light.test1",
        brightness={"10": "20", "30": "40"},
    )

    assert entry.data["entities"]["light.test1"] == {
        "brightness": {"10": "20", "30": "40"}
    }
    assert entry.data["entities"]["light.test2"] == other_before
    assert entry.data["friendly_name"] == "Living Room"


async def test_set_hue_and_saturation(hass: HomeAssistant):
    """Setting hue and saturation stores both and keeps the brightness curve."""

    entry = await _setup_entry(hass)

    await _call(
        hass,
        entry_id=entry.entry_id,
        entity_id="light.test1",
        hue=200,
        saturation=75,
    )

    assert entry.data["entities"]["light.test1"] == {
        "brightness": {"33": "1", "100": "30"},
        "hue": 200.0,
        "saturation": 75.0,
    }
    assert entry.data["entities"]["light.test2"]["hue"] == 120


async def test_clear_color_removes_hue_and_saturation(hass: HomeAssistant):
    """Clearing the color removes hue and saturation and keeps the brightness curve."""

    entry = await _setup_entry(hass)

    await _call(
        hass,
        entry_id=entry.entry_id,
        entity_id="light.test2",
        clear_color=True,
    )

    assert entry.data["entities"]["light.test2"] == {"brightness": {"50": "10"}}
    assert entry.data["entities"]["light.test1"] == {
        "brightness": {"33": "1", "100": "30"}
    }


async def test_entry_id_is_inferred_when_unambiguous(hass: HomeAssistant):
    """Without entry_id the entry controlling the entity is used."""

    entry = await _setup_entry(hass)

    await _call(hass, entity_id="light.test1", brightness={"5": "6"})

    assert entry.data["entities"]["light.test1"] == {"brightness": {"5": "6"}}


async def test_reject_entity_not_controlled_by_entry(hass: HomeAssistant):
    """An entity the entry does not control is rejected and nothing is written."""

    entry = await _setup_entry(hass)
    before = dict(entry.data["entities"])

    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            entry_id=entry.entry_id,
            entity_id="light.test_temp",
            brightness={"1": "2"},
        )

    with pytest.raises(ServiceValidationError):
        await _call(hass, entity_id="light.test_temp", brightness={"1": "2"})

    assert dict(entry.data["entities"]) == before


async def test_hue_requires_saturation(hass: HomeAssistant):
    """Hue and saturation must be given together."""

    entry = await _setup_entry(hass)

    with pytest.raises(vol.Invalid):
        await _call(
            hass,
            entry_id=entry.entry_id,
            entity_id="light.test1",
            hue=10,
        )
