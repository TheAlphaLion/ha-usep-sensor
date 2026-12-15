"""Parsers: JSON and CSV give the same period dicts."""

from __future__ import annotations

from datetime import date

from custom_components.usep import coordinator as c

from .helpers import SGT, csv_text, day_rows

DAY = date(2026, 12, 13)


def test_json_settled_and_forecast_rows() -> None:
    rows = day_rows(DAY, settled_through=20)
    periods = c._parse_json(rows, DAY, SGT)
    assert len(periods) == 48

    settled, forecast = periods[20], periods[21]
    assert settled["period"] == "10:00-10:30"
    assert settled["period_dt"].isoformat() == "2026-12-13T10:00:00+08:00"
    assert settled["is_forecast"] is False
    assert settled["rusep"] == settled["usep"]
    assert settled["map_value"] is not None
    assert settled["mapt"] == 1500.0
    assert settled["tpc_applied"] is False

    assert forecast["is_forecast"] is True
    assert forecast["rusep"] is None
    assert forecast["map_value"] is None
    assert forecast["tpc_applied"] is None


def test_json_wrapped_in_data_key() -> None:
    periods = c._parse_json({"data": day_rows(DAY, None)}, DAY, SGT)
    assert len(periods) == 48


def test_json_unexpected_shape() -> None:
    assert c._parse_json("nonsense", DAY, SGT) == []


def test_csv_matches_json() -> None:
    rows = day_rows(DAY, settled_through=20)
    from_json = c._parse_json(rows, DAY, SGT)
    from_csv = c._parse_csv(csv_text(rows), DAY, SGT)
    assert len(from_csv) == 48
    for a, b in zip(from_json, from_csv, strict=True):
        assert a == b


def test_last_period_label() -> None:
    periods = c._parse_json(day_rows(DAY, None), DAY, SGT)
    assert periods[-1]["period"] == "23:30-00:00"
    assert periods[-1]["period_dt"].isoformat() == "2026-12-13T23:30:00+08:00"


def test_period_to_dt_rejects_garbage() -> None:
    assert c._period_to_dt("", DAY, SGT) is None
    assert c._period_to_dt("xx:yy-zz", DAY, SGT) is None


def test_yes_no_flag() -> None:
    assert c._to_bool_yn("Yes") is True
    assert c._to_bool_yn(' "No" ') is False
    assert c._to_bool_yn("-") is None
    assert c._to_bool_yn(None) is None


def test_to_float_handles_separators_and_dashes() -> None:
    assert c._to_float("6,931.86") == 6931.86
    assert c._to_float("-") is None
    assert c._to_float("N/A") is None
