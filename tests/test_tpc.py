"""Temporary Price Cap estimate and the MAP self-check."""

from __future__ import annotations

from datetime import date, timedelta

from custom_components.usep import coordinator as c

from .helpers import (
    SGT,
    day_rows,
    map_inclusive,
    map_preceding,
    period_dt,
    price,
    slot_of,
)

DAY = date(2026, 12, 13)
YESTERDAY = DAY - timedelta(days=1)


def _window(days: list[date]) -> dict:
    """Rolling window as the coordinator builds it (RUSEP/USEP per period)."""
    return {period_dt(d, i): price(slot_of(d, i)) for d in days for i in range(48)}


def test_implied_map_conventions() -> None:
    window = _window([YESTERDAY, DAY])
    t = period_dt(DAY, 20)
    assert c._implied_map(t, window, include_target=True) == map_inclusive(slot_of(DAY, 20))
    assert c._implied_map(t, window, include_target=False) == map_preceding(slot_of(DAY, 20))


def test_implied_map_gap_returns_none() -> None:
    window = _window([DAY])  # no yesterday → early periods can't be computed
    assert c._implied_map(period_dt(DAY, 5), window) is None


def _periods(settled_through: int, **kwargs) -> list[dict]:
    return c._parse_json(day_rows(DAY, settled_through, **kwargs), DAY, SGT)


def test_settled_rows_pass_through() -> None:
    periods, mapt, applied = c._apply_tpc(_periods(47, tpc_applied="Yes"), {}, None, None)
    assert all(p["tpc_method"] == "confirmed" for p in periods)
    assert all(p["tpc_status"] == "Capped" for p in periods)
    assert all(p["usep_effective"] == p["usep"] for p in periods)
    assert mapt == 1500.0 and applied is True


def test_forecast_capped_when_implied_map_above_mapt() -> None:
    window = _window([YESTERDAY, DAY])
    periods, *_ = c._apply_tpc(_periods(20, mapt=100.0), window, None, None)
    fc = periods[30]
    assert fc["tpc_method"] == "implied_map"
    assert fc["tpc_status"] == "Capped"
    assert fc["usep_effective"] == min(fc["usep"], 100.0)
    assert fc["usep_raw"] == fc["usep"]


def test_forecast_not_capped_below_mapt() -> None:
    window = _window([YESTERDAY, DAY])
    periods, *_ = c._apply_tpc(_periods(20, mapt=5000.0), window, None, None)
    assert periods[30]["tpc_status"] == "Not Capped"
    assert periods[30]["usep_effective"] == periods[30]["usep"]


def test_carry_forward_without_window() -> None:
    periods, *_ = c._apply_tpc(_periods(20, mapt=100.0, tpc_applied="Yes"), {}, None, None)
    assert periods[30]["tpc_method"] == "carry_forward"
    assert periods[30]["tpc_status"] == "Capped"


def test_no_history_is_unknown() -> None:
    periods = c._parse_json(day_rows(DAY, None), DAY, SGT)
    periods, *_ = c._apply_tpc(periods, {}, None, None)
    assert periods[0]["tpc_method"] == "none"
    assert periods[0]["tpc_status"] == "Unknown"


def test_map_check_inclusive_matches() -> None:
    periods = _periods(40, map_fn=map_inclusive)
    check = c._map_check(periods, _window([YESTERDAY, DAY]))
    assert check["rows"] == 41
    assert check["verdict"] == "inclusive_matches"
    assert check["mae_inclusive"] < 0.01


def test_map_check_preceding_matches() -> None:
    periods = _periods(40, map_fn=map_preceding)
    check = c._map_check(periods, _window([YESTERDAY, DAY]))
    assert check["verdict"] == "preceding_matches"


def test_map_check_neither() -> None:
    periods = _periods(40, map_fn=lambda slot: map_inclusive(slot) + 7.5)
    check = c._map_check(periods, _window([YESTERDAY, DAY]))
    assert check["verdict"] == "neither_matches"


def test_map_check_needs_rows() -> None:
    periods = _periods(5)
    check = c._map_check(periods, _window([YESTERDAY, DAY]))
    assert check["rows"] == 6
    assert check["verdict"] == "insufficient_data"


def test_map_check_skips_rows_without_full_window() -> None:
    check = c._map_check(_periods(40), _window([DAY]))
    assert check["rows"] == 0
