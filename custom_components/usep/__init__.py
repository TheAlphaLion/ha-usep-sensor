"""
USEP — Singapore Electricity Price
Home Assistant custom integration.

Fetches real-time and forecast electricity prices from the Energy Market
Company (EMC) NEMS Prices page and exposes them as sensor entities.
"""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import SG_TIMEZONE
from .coordinator import USEPConfigEntry, USEPCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: USEPConfigEntry) -> bool:
    """Set up USEP from a config entry."""
    # Load the time zone off the event loop once; everything else reuses it.
    tz = await dt_util.async_get_time_zone(SG_TIMEZONE)
    assert tz is not None
    coordinator = USEPCoordinator(hass, entry, tz)
    # Listeners are tied to the entry, so HA removes them again if the first
    # refresh fails and setup is retried later.
    coordinator.async_start_schedule()
    # Raises ConfigEntryNotReady if EMC can't be reached: HA retries setup
    # with backoff (after startup has finished) instead of loading the
    # entry with every sensor unavailable.
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: USEPConfigEntry) -> bool:
    """Unload a config entry. Time listeners and the coordinator are cleaned up
    automatically through the entry's unload callbacks."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
