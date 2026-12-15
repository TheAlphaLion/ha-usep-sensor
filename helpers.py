"""Synthetic EMC data for the tests.

The row shape follows what the parsers read (JSON keys and the CSV column
layout in const.py). Prices are made up; they are not real NEMS data.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
import io
import math
from zoneinfo import ZoneInfo

SGT = ZoneInfo("Asia/Singapore")
EPOCH = date(2026, 1, 1)
BASE = "https://www.nems.emcsg.com/api/sitecore/DataSync"


def slot_of(day: date, i: int) -> int:
    """Global half-hour index (period i of `day`)."""
    return (day - EPOCH).days * 48 + i


def price(slot: int) -> float:
    """Duck-curve-ish USEP ($/MWh) that differs a little from day to day."""
    i = slot % 48
    h = i / 2
    base = (
        140
        + 60 * math.sin((h - 9) / 24 * 2 * math.pi)
        + 45 * math.exp(-((h - 19) ** 2) / 4)
    )
    return round(base + (slot // 48 % 5) * 3.17 + (i % 7) * 1.31, 2)


def map_inclusive(slot: int) -> float:
    """MAP as the 48 periods ending at (and including) the period."""
    return round(sum(price(slot - k) for k in range(48)) / 48, 2)


def map_preceding(slot: int) -> float:
    """MAP as the 48 periods before the period."""
    return round(sum(price(slot - k) for k in range(1, 49)) / 48, 2)


def period_label(i: int) -> str:
    start = datetime(2000, 1, 1) + timedelta(minutes=30 * i)
    end = start + timedelta(minutes=30)
    return f"{start:%H:%M}-{end:%H:%M}"


def period_dt(day: date, i: int) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=SGT) + timedelta(minutes=30 * i)


def day_rows(
    day: date,
    settled_through: int | None,
    *,
    mapt: float = 1500.0,
    map_fn=map_inclusive,
    tpc_applied: str = "No",
) -> list[dict]:
    """JSON rows for one day; periods 0..settled_through are settled."""
    rows = []
    for i in range(48):
        slot = slot_of(day, i)
        usep = price(slot)
        settled = settled_through is not None and i <= settled_through
        rows.append({
            "Date": day.strftime("%d-%b-%y"),
            "Period": period_label(i),
            "Demand": round(6000 + 1500 * math.sin((i / 2 - 8) / 24 * 2 * math.pi), 2),
            "Solar": round(max(0.0, 1100 * math.sin((i / 2 - 7) / 12 * math.pi)), 2),
            "USEP": usep,
            "RUSEP": usep if settled else "-",
            "MAP": map_fn(slot) if settled else "-",
            "MAPT": mapt if settled else "-",
            "TPC Applied": tpc_applied if settled else "-",
        })
    return rows


def csv_text(rows: list[dict]) -> str:
    """Same rows in the CSV layout (numbers with thousands separators, quoted)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "DATE", "PERIOD", "DEMAND (MW)", "SOLAR (MW)", "COL4", "USEP ($/MWh)",
        "COL6", "COL7", "RUSEP ($/MWh)", "MAP ($/MWh)", "MAPT ($/MWh)", "TPC APPLIED",
    ])
    for r in rows:
        writer.writerow([
            r["Date"], r["Period"], f'{r["Demand"]:,.2f}', f'{r["Solar"]:,.2f}', "0",
            r["USEP"], "0", "0", r["RUSEP"], r["MAP"], r["MAPT"], r["TPC Applied"],
        ])
    return buf.getvalue()


def url(kind: str, value: int, day: date) -> str:
    path = "Get" if kind == "json" else "DataDownload"
    iso = day.isoformat()
    return f"{BASE}/{path}?value={value}&fromDate={iso}&toDate={iso}&tpcValue=1"
