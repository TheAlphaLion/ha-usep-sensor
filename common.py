"""Shared test helpers that need Home Assistant."""

from __future__ import annotations

from datetime import datetime

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.usep.const import DOMAIN

PREFIX = "sensor.usep_singapore_electricity_price_"


async def setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add and set up a USEP config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={},
        title="USEP — Singapore Electricity Price",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def move_to(hass: HomeAssistant, freezer, when: datetime) -> None:
    """Jump the clock to `when` and run everything that became due."""
    freezer.move_to(when)
    async_fire_time_changed(hass, when)
    await hass.async_block_till_done(wait_background_tasks=True)


def state(hass: HomeAssistant, name: str):
    """State object of sensor.usep_singapore_electricity_price_<name>."""
    return hass.states.get(PREFIX + name)
