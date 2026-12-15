"""Fetch schedule, confirmation, retries, staleness and midnight handling."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from .common import move_to, setup_entry, state
from .helpers import SGT, price, slot_of

DAY = date(2026, 12, 13)
YESTERDAY = DAY - timedelta(days=1)
TOMORROW = DAY + timedelta(days=1)


def at(h: int, m: int, s: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, h, m, s, tzinfo=SGT)


async def _start(hass, emc, freezer, when: datetime, settled_through: int) -> None:
    """Set up at `when` with today's periods settled through `settled_through`."""
    freezer.move_to(when)
    emc.set_day(YESTERDAY, 47)
    emc.set_day(DAY, settled_through)
    emc.publish()
    await setup_entry(hass)


def _status(hass):
    st = state(hass, "usep_data_status")
    return st.state, st.attributes


async def test_confirmed_when_current_period_published(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    # Before :32 the 20:30 row isn't published yet — no retries, just pending
    assert _status(hass)[0] == "forecast_pending"

    emc.set_day(DAY, 41)
    emc.publish()
    await move_to(hass, freezer, at(20, 32, 30))

    status, attrs = _status(hass)
    assert status == "confirmed"
    assert attrs["confirm_method"] == "settled"
    assert attrs["fetch_attempts"] == 2
    assert attrs["settled_seen_at"].startswith("2026-12-13T20:32:30")
    assert state(hass, "usep_current").attributes["current_is_forecast"] is False


async def test_retries_until_published(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    await move_to(hass, freezer, at(20, 32, 30))
    assert _status(hass)[0] == "forecast_pending"   # fetched, but 20:30 not out yet

    emc.set_day(DAY, 41)
    emc.publish()
    await move_to(hass, freezer, at(20, 33, 0))     # first retry, +30 s

    status, attrs = _status(hass)
    assert status == "confirmed"
    assert attrs["confirm_method"] == "settled"
    assert attrs["fetch_attempts"] == 3


async def test_fallback_after_retries(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    # :32:30 fetch, then retries at +30, +60, +90, +120 s — never published
    for t in (at(20, 32, 30), at(20, 33, 0), at(20, 34, 0), at(20, 35, 30)):
        await move_to(hass, freezer, t)
        assert _status(hass)[0] == "forecast_pending"
    await move_to(hass, freezer, at(20, 37, 30))

    status, attrs = _status(hass)
    assert status == "confirmed"
    assert attrs["confirm_method"] == "fallback"
    assert attrs["current_is_forecast"] is True
    assert attrs["fetch_attempts"] == 6
    # No further retries after the fallback
    emc.publish()
    await move_to(hass, freezer, at(20, 45))
    assert emc.requests() == []


async def test_failed_fetch_is_retried(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    emc.json_down = emc.csv_down = True
    emc.publish()
    await move_to(hass, freezer, at(20, 32, 30))
    status, attrs = _status(hass)
    assert status == "forecast_pending"
    assert attrs["last_fetch_success"].startswith("2026-12-13T20:31:00")

    emc.json_down = emc.csv_down = False
    emc.set_day(DAY, 41)
    emc.publish()
    await move_to(hass, freezer, at(20, 33, 0))
    assert _status(hass)[0] == "confirmed"


async def test_csv_fallback(hass, emc, freezer) -> None:
    emc.json_down = True
    await _start(hass, emc, freezer, at(20, 57, 30), settled_through=41)
    assert _status(hass)[0] == "confirmed"
    assert state(hass, "usep_current").state == str(price(slot_of(DAY, 41)))


async def test_stale_after_35_minutes(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 57, 30), settled_through=41)
    emc.json_down = emc.csv_down = True
    emc.publish()
    await move_to(hass, freezer, at(21, 0))
    assert _status(hass)[0] == "forecast_pending"
    for t in (at(21, 2, 30), at(21, 3, 0), at(21, 4, 0), at(21, 5, 30), at(21, 7, 30),
              at(21, 30), at(21, 32, 30)):
        await move_to(hass, freezer, t)
        assert _status(hass)[0] == "forecast_pending"   # last success < 35 min ago
    await move_to(hass, freezer, at(21, 33, 0))          # 35.5 min → stale

    status, attrs = _status(hass)
    assert status == "stale"
    assert attrs["last_fetch_success"].startswith("2026-12-13T20:57:30")
    # Cached forecast still drives the price sensors
    assert state(hass, "usep_current").state == str(price(slot_of(DAY, 43)))


async def test_midnight_without_tomorrow_cache(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(11, 0), settled_through=21)  # before noon
    emc.json_down = emc.csv_down = True
    emc.publish()
    await move_to(hass, freezer, at(23, 59))
    await move_to(hass, freezer, at(0, 0, 0, day=TOMORROW))

    assert state(hass, "usep_current").state == "unknown"
    assert state(hass, "usep_lowest_today").state == "unknown"
    assert _status(hass)[0] == "stale"


async def test_midnight_promotes_tomorrow(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    emc.json_down = emc.csv_down = True
    emc.publish()
    await move_to(hass, freezer, at(23, 59))
    await move_to(hass, freezer, at(0, 0, 0, day=TOMORROW))

    assert state(hass, "usep_current_period").state == "00:00-00:30"
    assert state(hass, "usep_current").state == str(price(slot_of(TOMORROW, 0)))
    assert state(hass, "usep_forecast_data_tomorrow").state == "0"


async def test_next_usep_at_2330_uses_tomorrow(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(23, 31), settled_through=47)
    assert state(hass, "usep_next_period").state == str(price(slot_of(TOMORROW, 0)))


async def test_tomorrow_fetched_once_per_period(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 31), settled_through=40)
    emc.publish()
    await move_to(hass, freezer, at(20, 32, 30))   # fetch (not yet published)
    await move_to(hass, freezer, at(20, 33, 0))    # retry
    assert emc.requests(12) == []                  # already fetched at setup

    await move_to(hass, freezer, at(21, 2, 30))
    assert len(emc.requests(12)) == 1


async def test_backfill_only_once(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 57, 30), settled_through=41)
    emc.publish()
    await move_to(hass, freezer, at(21, 2, 30))
    assert [u for u in emc.requests(10) if "2026-12-12" in u] == []


async def test_period_start_moves_on_from_cache(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 57, 30), settled_through=41)
    emc.publish()
    await move_to(hass, freezer, at(21, 0))

    assert emc.requests() == []
    assert state(hass, "usep_current_period").state == "21:00-21:30"
    status, attrs = _status(hass)
    assert status == "forecast_pending"
    assert attrs["last_updated"].startswith("2026-12-13T21:00:00")
    assert attrs["last_fetch_success"].startswith("2026-12-13T20:57:30")


async def test_map_check_attribute(hass, emc, freezer) -> None:
    await _start(hass, emc, freezer, at(20, 57, 30), settled_through=41)
    check = state(hass, "usep_tpc_status").attributes["map_check"]
    assert check["rows"] == 42
    assert check["verdict"] == "inclusive_matches"
