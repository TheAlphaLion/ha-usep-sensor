"""Setup, entities, unload and the config flow, in a real HA test instance."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.json import json_bytes

from custom_components.usep.const import DOMAIN
from custom_components.usep.sensor import UNRECORDED_ATTRIBUTES

from .common import PREFIX, move_to, setup_entry, state
from .helpers import SGT, price, slot_of

DAY = date(2026, 12, 13)
YESTERDAY = DAY - timedelta(days=1)
NOW = datetime(2026, 12, 13, 20, 57, 30, tzinfo=SGT)

EXPECTED = [
    "usep_current", "usep_next_period", "usep_peak_forecast", "usep_peak_today",
    "usep_lowest_today", "usep_lowest_forecast", "usep_tpc_status", "grid_demand",
    "solar_generation", "usep_current_period", "usep_data_status",
    "usep_forecast_data", "usep_peak_tomorrow", "usep_lowest_tomorrow",
    "usep_average_tomorrow", "usep_forecast_data_tomorrow",
]


async def test_setup_creates_entities(hass, emc, freezer) -> None:
    freezer.move_to(NOW)
    emc.set_day(YESTERDAY, 47)
    emc.set_day(DAY, 41)
    emc.publish()

    entry = await setup_entry(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert sorted(hass.states.async_entity_ids("sensor")) == sorted(PREFIX + n for n in EXPECTED)
    assert state(hass, "usep_current").state == str(price(slot_of(DAY, 41)))
    assert state(hass, "usep_data_status").state == "confirmed"
    assert state(hass, "usep_forecast_data").state == "48"
    assert state(hass, "usep_forecast_data_tomorrow").state == "48"
    # today + yesterday's backfill, and one tomorrow request
    assert len(emc.requests(10)) == 2
    assert len(emc.requests(12)) == 1

    device = dr.async_get(hass).async_get_device({(DOMAIN, "usep_emc")})
    assert device.entry_type is dr.DeviceEntryType.SERVICE


async def test_big_attributes_are_not_recorded(hass, emc, freezer) -> None:
    freezer.move_to(NOW)
    emc.set_day(YESTERDAY, 47)
    emc.set_day(DAY, 41)
    emc.publish()
    await setup_entry(hass)

    st = state(hass, "usep_forecast_data")
    assert "forecast_table" in st.attributes           # still there for dashboards
    assert UNRECORDED_ATTRIBUTES <= st.state_info["unrecorded_attributes"]

    # What the recorder would store per write, for every sensor
    skip = set(UNRECORDED_ATTRIBUTES) | {"attribution", "restored", "supported_features"}
    sizes = {
        eid: len(json_bytes({k: v for k, v in hass.states.get(eid).attributes.items()
                             if k not in skip}))
        for eid in hass.states.async_entity_ids("sensor")
    }
    print("\nrecorded attribute bytes per write:", max(sizes.values()), "max")
    assert max(sizes.values()) < 1024


async def test_setup_retries_when_emc_down(hass, emc, freezer) -> None:
    freezer.move_to(NOW)
    emc.set_day(DAY, 41)
    emc.json_down = emc.csv_down = True
    emc.publish()

    entry = await setup_entry(hass)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    # Only today's JSON + CSV were tried — no backfill, no tomorrow fetch
    assert len(emc.requests()) == 2

    # EMC comes back: HA's own retry sets the entry up
    emc.set_day(YESTERDAY, 47)
    emc.json_down = emc.csv_down = False
    emc.publish()
    await move_to(hass, freezer, NOW + timedelta(seconds=10))
    assert entry.state is ConfigEntryState.LOADED

    # Listeners from the failed attempt were removed: one fetch per trigger
    emc.publish()
    await move_to(hass, freezer, datetime(2026, 12, 13, 21, 2, 30, tzinfo=SGT))
    assert len(emc.requests(10)) == 1


async def test_unload_stops_fetching(hass, emc, freezer) -> None:
    freezer.move_to(NOW)
    emc.set_day(YESTERDAY, 47)
    emc.set_day(DAY, 41)
    emc.publish()
    entry = await setup_entry(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED

    emc.publish()
    await move_to(hass, freezer, datetime(2026, 12, 13, 21, 2, 30, tzinfo=SGT))
    assert emc.requests() == []


async def test_config_flow(hass, emc, freezer) -> None:
    freezer.move_to(NOW)
    emc.set_day(YESTERDAY, 47)
    emc.set_day(DAY, 41)
    emc.publish()

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # A second instance is refused
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"
