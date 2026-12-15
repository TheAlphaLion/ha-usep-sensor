"""Today/tomorrow aggregates (pure functions)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from custom_components.usep import coordinator as c
from custom_components.usep.const import STATUS_CONFIRMED, STATUS_FORECAST_PENDING

from .helpers import SGT, day_rows

DAY = date(2026, 12, 13)


def _augmented(day: date, settled_through: int | None) -> list[dict]:
    periods = c._parse_json(day_rows(day, settled_through), day, SGT)
    periods, *_ = c._apply_tpc(periods, {}, 1500.0, False)
    return periods


def test_current_next_and_table() -> None:
    periods = _augmented(DAY, 41)
    now = datetime(2026, 12, 13, 20, 32, 30, tzinfo=SGT)
    data = c._process(periods, now, STATUS_CONFIRMED)
    assert data["current_period"] == "20:30-21:00"
    assert data["current_usep"] == periods[41]["usep_effective"]
    assert data["next_usep"] == periods[42]["usep_effective"]
    assert data["current_settled"] is True
    assert data["current_is_forecast"] is False
    assert data["data_confirmed"] is True
    assert sum(r["is_current"] for r in data["forecast_table"]) == 1
    assert data["periods_total"] == 48
    assert data["periods_forecast"] == 6


def test_unconfirmed_current_counts_as_forecast() -> None:
    periods = _augmented(DAY, 41)
    now = datetime(2026, 12, 13, 20, 31, tzinfo=SGT)
    data = c._process(periods, now, STATUS_FORECAST_PENDING)
    assert data["current_settled"] is True
    assert data["current_is_forecast"] is True


def test_yesterdays_data_is_not_used_for_today() -> None:
    """Midnight with only yesterday's data: no fallback to yesterday's 00:00."""
    periods = _augmented(DAY - timedelta(days=1), 47)
    now = datetime(2026, 12, 13, 0, 5, tzinfo=SGT)
    data = c._process(periods, now, STATUS_FORECAST_PENDING)
    assert data["current_usep"] is None
    assert data["current_period"] is None
    assert data["peak_usep_today"] is None
    assert data["lowest_usep_today"] is None
    assert data["forecast_table"] == []


def test_lowest_today_vs_lowest_forecast() -> None:
    periods = _augmented(DAY, 41)
    now = datetime(2026, 12, 13, 20, 40, tzinfo=SGT)
    data = c._process(periods, now, STATUS_CONFIRMED)
    assert data["lowest_usep_today"] == min(p["usep_effective"] for p in periods)
    future = [p for p in periods if p["period_dt"] > now]
    assert data["lowest_forecast_usep"] == min(p["usep_effective"] for p in future)


def test_tomorrow_empty_defaults() -> None:
    data = c._process_tomorrow([], datetime(2026, 12, 13, 9, 0, tzinfo=SGT))
    assert data["tomorrow_available"] is False
    assert data["forecast_table_tomorrow"] == []


def test_tomorrow_aggregates() -> None:
    periods = _augmented(DAY + timedelta(days=1), None)
    data = c._process_tomorrow(periods, datetime(2026, 12, 13, 13, 0, tzinfo=SGT))
    values = [p["usep_effective"] for p in periods]
    assert data["tomorrow_available"] is True
    assert data["peak_usep_tomorrow"] == max(values)
    assert data["lowest_usep_tomorrow"] == min(values)
    assert data["periods_tomorrow"] == 48
