"""
USEPCoordinator — fetches Singapore electricity price data from EMC.

Update schedule (two triggers per half-hour period):

  Trigger 1 — period start  HH:00:00 and HH:30:00
    Re-processes cached data immediately (no HTTP call) so "USEP Current"
    moves to the new period on time. data_status = "forecast_pending".

  Trigger 2 — confirmed fetch  HH:02:SS and HH:32:SS
    SS is a random second between 10 and 55, chosen once at startup, so
    HA instances don't all hit EMC at the same moment.
    data_status becomes "confirmed" only when the fetch succeeds AND EMC
    has published the current period (its row is settled). If the fetch
    fails, or EMC hasn't published the current period yet, the coordinator
    retries after 30, 60, 90 and 120 s (SETTLE_RETRY_DELAYS). If the last
    retry still finds the row unsettled, it confirms anyway — the 1.0.8
    behaviour — with confirm_method = "fallback" and
    current_is_forecast = true, and logs a warning.
    After noon SGT the first successful fetch of each period also refreshes
    tomorrow's forecast (EMC updates it continuously).

  No successful fetch for STALE_AFTER_MINUTES (35) → data_status "stale".
  Separate timestamps say what happened when:
    last_fetch_success — last time EMC returned data
    last_updated       — last time the sensors were recalculated
                         (also at :00/:30 from cache)

Today's data only:
  Today's aggregates (current, peaks, lowest, table, chart) only ever use
  periods dated today. If EMC is unreachable across midnight and there is
  no cached tomorrow forecast to promote, today's sensors go unknown
  instead of showing yesterday's prices.

next_usep at period 48 (23:30–00:00):
  The today-only list has no period 49, so the first cached tomorrow
  period (00:00–00:30) is used instead when available.

Midnight rollover:
  At every period-start tick and before each fetch, if the cached
  today-data is dated yesterday AND the cached tomorrow-periods cover the
  new day, they are promoted to the today cache and the tomorrow cache is
  cleared — so "USEP Current" is right from 00:00:00 even during an
  overnight EMC outage.

Data source:
  JSON  GET /api/sitecore/DataSync/Get?value=10&fromDate=...           (primary)
  CSV   GET /api/sitecore/DataSync/DataDownload?value=10&fromDate=...  (fallback)
  All requests use Home Assistant's shared aiohttp session.

  The response includes all 48 half-hour periods for the date:
  - Settled periods have RUSEP populated
  - Forecast periods have RUSEP "-"

Temporary Price Cap (TPC) awareness (since 1.0.8):
  EMC publishes USEP as `min(RUSEP, MAPT)` whenever MAP (the trailing
  48-period moving average of the uncapped reference price, RUSEP) is
  above MAPT. MAP / MAPT / TPC Applied are only populated for settled
  periods, so forecast periods get an estimate:

    Approach 2 (primary) — implied MAP: rebuild the trailing 48-period
      average from a rolling price window (RUSEP for settled periods, the
      raw forecast USEP as a working estimate for the rest). A one-time
      backfill of yesterday's prices seeds the window after a restart.
    Approach 1 (fallback) — carry-forward: reuse the last confirmed TPC
      Applied flag and MAPT while the window isn't complete yet.

  MAP self-check (since 1.0.9): every settled period carries EMC's own
  MAP, so each build recomputes it from the same window both ways — window
  including the period itself, and the 48 periods before it — and reports
  the errors and a verdict in the `map_check` attribute of
  "USEP TPC Status". That validates the implied-MAP model against real
  data and says which window convention EMC uses
  (const.TPC_MAP_WINDOW_INCLUDES_TARGET).

  Every period carries `usep_raw` (EMC's number) and `usep_effective`
  (the TPC-aware number used by all aggregates, charts and sensors).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import csv
from datetime import date, datetime, time, timedelta, tzinfo
import io
import logging
import random
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_utc_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONFIRMED_FETCH_MINUTES,
    CONFIRMED_FETCH_OFFSET_MINUTES,
    CSV_COL_DATE,
    CSV_COL_DEMAND,
    CSV_COL_MAP,
    CSV_COL_MAPT,
    CSV_COL_PERIOD,
    CSV_COL_RUSEP,
    CSV_COL_SOLAR,
    CSV_COL_TPC_APPLIED,
    CSV_COL_USEP,
    DOMAIN,
    ENDPOINT_CSV,
    ENDPOINT_CSV_TOMORROW,
    ENDPOINT_JSON,
    ENDPOINT_JSON_TOMORROW,
    HTTP_TIMEOUT_SECONDS,
    MAP_CHECK_MATCH_TOLERANCE,
    MAP_CHECK_MIN_ROWS,
    REQUEST_HEADERS,
    SETTLE_RETRY_DELAYS,
    STALE_AFTER_MINUTES,
    STATUS_CONFIRMED,
    STATUS_FORECAST_PENDING,
    STATUS_STALE,
    TOMORROW_FORECAST_AVAILABLE_HOUR,
    TPC_MAP_WINDOW_INCLUDES_TARGET,
    TPC_MOVING_AVERAGE_PERIODS,
    TPC_PRICE_WINDOW_MAX_AGE_HOURS,
)

_LOGGER = logging.getLogger(__name__)

PERIOD = timedelta(minutes=30)


class USEPCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Manages all USEP data fetching and processing."""

    config_entry: USEPConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, tz: tzinfo) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        self._tz = tz
        self._session = async_get_clientsession(hass)
        self._cached_periods: list[dict] = []
        self._cached_tomorrow_periods: list[dict] = []
        # Random second within the :02/:32 minute — fixed per HA instance
        self._fetch_second: int = random.randint(10, 55)
        # ── TPC rolling state (see module docstring) ────────────────────────
        # period_dt -> best-known underlying price (RUSEP if settled, else
        # the raw forecast USEP as a working estimate).
        self._price_window: dict[datetime, float] = {}
        self._last_mapt: float | None = None
        self._last_tpc_applied: bool | None = None
        self._map_verdict_logged: str | None = None
        # ── Fetch / confirmation bookkeeping ─────────────────────────────────
        self._last_fetch_success: datetime | None = None
        self._last_fetch_attempt: datetime | None = None
        self._status_period: datetime | None = None  # period the counters below describe
        self._attempts = 0                            # fetch attempts in that period
        self._settled_seen_at: datetime | None = None
        self._confirmed_period: datetime | None = None
        self._confirm_method: str | None = None
        self._tomorrow_fetched_for: datetime | None = None
        self._retry_index = 0
        self._retry_cancel: Callable[[], None] | None = None
        self._schedule_active = False
        _LOGGER.info(
            "USEP: confirmed fetch will run at :02:%02d and :32:%02d each hour",
            self._fetch_second, self._fetch_second,
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    @callback
    def async_start_schedule(self) -> None:
        """Register the time triggers (removed automatically on unload, and if
        the first refresh fails and setup is retried)."""
        entry = self.config_entry
        # Matched in UTC: SGT is UTC+8, so the minutes line up with SGT period
        # boundaries whatever time zone Home Assistant itself is set to.
        # Trigger 1: advance the current-period pointer at period start
        entry.async_on_unload(
            async_track_utc_time_change(
                self.hass, self._on_period_start, minute=[0, 30], second=0
            )
        )
        # Trigger 2: fetch the confirmed price from EMC
        entry.async_on_unload(
            async_track_utc_time_change(
                self.hass, self._on_confirmed_fetch,
                minute=list(CONFIRMED_FETCH_MINUTES), second=self._fetch_second,
            )
        )
        self._schedule_active = True

    async def async_shutdown(self) -> None:
        """Cancel a pending retry, then let the base class clean up."""
        self._schedule_active = False
        self._cancel_retry()
        await super().async_shutdown()

    # ── Time callbacks ────────────────────────────────────────────────────────

    @callback
    def _on_period_start(self, _now: datetime) -> None:
        """HH:00 / HH:30 — move to the new period using cached data."""
        now = self._now()
        self._cancel_retry()
        # Midnight rollover is checked here too (not only before a fetch),
        # so "USEP Current" is right from 00:00:00 during an EMC outage.
        self._maybe_promote_tomorrow(now)
        if self._cached_periods:
            self._apply_cache()
        else:
            self.hass.async_create_task(self.async_refresh())

    @callback
    def _on_confirmed_fetch(self, _now: datetime) -> None:
        """HH:02:SS / HH:32:SS — fetch fresh data from EMC."""
        self._cancel_retry()
        self._retry_index = 0
        self.hass.async_create_task(self.async_refresh())

    @callback
    def _schedule_retry(self) -> bool:
        """Schedule the next settle/failure retry. False when none are left."""
        if not self._schedule_active or self._retry_index >= len(SETTLE_RETRY_DELAYS):
            return False
        delay = SETTLE_RETRY_DELAYS[self._retry_index]
        self._retry_index += 1
        self._cancel_retry()
        self._retry_cancel = async_call_later(self.hass, delay, self._on_retry)
        return True

    @callback
    def _on_retry(self, _now: datetime) -> None:
        self._retry_cancel = None
        self.hass.async_create_task(self.async_refresh())

    @callback
    def _cancel_retry(self) -> None:
        if self._retry_cancel is not None:
            self._retry_cancel()
            self._retry_cancel = None

    # ── Period bookkeeping ────────────────────────────────────────────────────

    def _now(self) -> datetime:
        return dt_util.now(self._tz)

    def _roll_period(self, now: datetime) -> None:
        """Reset the per-period counters when a new half-hour has started."""
        start = _period_start(now)
        if start != self._status_period:
            self._status_period = start
            self._attempts = 0
            self._settled_seen_at = None
            self._retry_index = 0

    def _status(self, now: datetime) -> str:
        if (
            self._last_fetch_success is None
            or now - self._last_fetch_success > timedelta(minutes=STALE_AFTER_MINUTES)
        ):
            return STATUS_STALE
        if self._confirmed_period == _period_start(now):
            return STATUS_CONFIRMED
        return STATUS_FORECAST_PENDING

    def _maybe_promote_tomorrow(self, now: datetime) -> None:
        """
        Promote cached tomorrow-periods to today's cache once the date has
        rolled over, and clear the tomorrow cache at the same time.
        Idempotent — it only acts once the cached today-date is behind.
        """
        if not self._cached_periods or not self._cached_tomorrow_periods:
            return
        cached_date = _first_date(self._cached_periods)
        tomorrow_cache_date = _first_date(self._cached_tomorrow_periods)
        if (
            cached_date is not None
            and cached_date < now.date()
            and tomorrow_cache_date == now.date()
        ):
            _LOGGER.info(
                "USEP: midnight rollover — promoting cached tomorrow periods "
                "to today cache and clearing tomorrow cache"
            )
            self._cached_periods = self._cached_tomorrow_periods
            self._cached_tomorrow_periods = []

    @callback
    def _apply_cache(self) -> None:
        """Re-process cached periods without an HTTP fetch."""
        try:
            now = self._now()
            self._roll_period(now)
            self.async_set_updated_data(self._build(now))
        except Exception:  # noqa: BLE001 — never let a tick kill the schedule
            _LOGGER.exception("USEP: cache re-process failed")

    # ── TPC rolling window (see module docstring) ─────────────────────────────

    def _update_price_window(self, periods: list[dict], now: datetime) -> None:
        """
        Upsert per-period prices into the rolling window (RUSEP if settled,
        else the raw forecast USEP), then drop anything too old to matter.
        """
        for p in periods:
            pdt = p.get("period_dt")
            if pdt is None:
                continue
            value = p["rusep"] if p.get("rusep") is not None else p["usep"]
            self._price_window[pdt] = value

        cutoff = now - timedelta(hours=TPC_PRICE_WINDOW_MAX_AGE_HOURS)
        for stale_dt in [dt for dt in self._price_window if dt < cutoff]:
            del self._price_window[stale_dt]

    def _augment_with_tpc(self, periods: list[dict], now: datetime) -> list[dict]:
        """Update the rolling window, then annotate periods for TPC-aware display."""
        if not periods:
            return []
        periods = sorted(periods, key=_sort_key)
        self._update_price_window(periods, now)
        periods, self._last_mapt, self._last_tpc_applied = _apply_tpc(
            periods, self._price_window, self._last_mapt, self._last_tpc_applied,
        )
        return periods

    async def _ensure_backfill(self, now: datetime) -> None:
        """
        Seed the rolling window with yesterday's settled prices so implied MAP
        (and the MAP self-check) cover the full trailing window straight after
        a restart. No HTTP call once the window already reaches back to
        yesterday 00:00. Only called after a successful fetch, so it never
        adds waiting time while EMC is down.
        """
        yesterday = now.date() - timedelta(days=1)
        earliest_needed = datetime.combine(yesterday, time(0, 0), tzinfo=self._tz)
        if self._price_window and min(self._price_window) <= earliest_needed:
            return
        iso = yesterday.isoformat()
        periods = await self._fetch_periods(
            json_url=ENDPOINT_JSON.format(date=iso),
            csv_url=ENDPOINT_CSV.format(date=iso),
            base_date=yesterday,
            label="backfill",
        )
        if periods:
            self._update_price_window(periods, now)
            _LOGGER.info(
                "USEP: backfilled %d periods from %s for the TPC moving-average window",
                len(periods), iso,
            )
        else:
            _LOGGER.warning(
                "USEP: backfill fetch for %s failed — TPC forecasting will use "
                "carry-forward (Approach 1) until enough history accumulates",
                iso,
            )

    # ── Main fetch ────────────────────────────────────────────────────────────

    async def _async_update_data(self) -> dict[str, Any]:
        now = self._now()
        self._maybe_promote_tomorrow(now)
        self._roll_period(now)
        self._attempts += 1
        self._last_fetch_attempt = now
        period_start = _period_start(now)

        periods = await self._fetch_day(now.date())
        fetched = bool(periods)

        if fetched:
            self._cached_periods = periods
            self._last_fetch_success = now
            await self._ensure_backfill(now)
        elif self._cached_periods:
            _LOGGER.warning("USEP: fetch failed — using cached data from previous cycle")
        else:
            raise UpdateFailed(
                "Could not fetch USEP data and no cache is available. "
                "Check HA logs and verify nems.emcsg.com is reachable."
            )

        # Tomorrow's forecast: once per period, on the first successful fetch
        # after noon (so retries don't repeat it).
        if (
            fetched
            and now.hour >= TOMORROW_FORECAST_AVAILABLE_HOUR
            and self._tomorrow_fetched_for != period_start
        ):
            tomorrow_periods = await self._fetch_tomorrow(now.date())
            if tomorrow_periods:
                self._cached_tomorrow_periods = tomorrow_periods
                self._tomorrow_fetched_for = period_start

        self._update_confirmation(now, fetched)
        return self._build(now)

    def _update_confirmation(self, now: datetime, fetched: bool) -> None:
        """Decide whether this period is confirmed, or schedule a retry."""
        period_start = _period_start(now)
        current = _find_current(self._cached_periods, now)
        settled = fetched and current is not None and not current["is_forecast"]

        if settled:
            if self._settled_seen_at is None:
                self._settled_seen_at = now
                if self._attempts > 1:
                    _LOGGER.info(
                        "USEP: %s published by EMC on fetch attempt %d (%s)",
                        current["period"], self._attempts, now.strftime("%H:%M:%S"),
                    )
            self._confirmed_period = period_start
            self._confirm_method = "settled"
            self._cancel_retry()
            return

        if self._confirmed_period == period_start:
            return  # already confirmed earlier in this period
        if now - period_start < timedelta(minutes=CONFIRMED_FETCH_OFFSET_MINUTES):
            return  # before :02 — the scheduled fetch will handle it
        if self._schedule_retry():
            _LOGGER.debug(
                "USEP: %s — retry %d scheduled",
                "fetch failed" if not fetched else "current period not published yet",
                self._retry_index,
            )
            return
        if fetched and current is not None:
            # Retries used up and EMC still hasn't published this period:
            # confirm anyway (1.0.8 behaviour) but say so.
            self._confirmed_period = period_start
            self._confirm_method = "fallback"
            _LOGGER.warning(
                "USEP: EMC still shows %s as a forecast after %d fetch attempts — "
                "marking data confirmed anyway (confirm_method=fallback, "
                "current_is_forecast=true)",
                current["period"], self._attempts,
            )

    def _build(self, now: datetime) -> dict[str, Any]:
        """Assemble the coordinator data dict from the caches."""
        today_periods = self._augment_with_tpc(self._cached_periods, now)
        status = self._status(now)
        data = _process(today_periods, now, status)

        tomorrow_periods = (
            self._augment_with_tpc(self._cached_tomorrow_periods, now)
            if self._cached_tomorrow_periods else []
        )
        data.update(_process_tomorrow(tomorrow_periods, now))

        # next_usep at 23:30: today's list has no period 49 → use tomorrow 00:00
        if (
            data.get("current_usep") is not None
            and data.get("next_usep") is None
            and tomorrow_periods
            and tomorrow_periods[0]["period_dt"] is not None
            and tomorrow_periods[0]["period_dt"].date() == now.date() + timedelta(days=1)
        ):
            data["next_usep"] = tomorrow_periods[0]["usep_effective"]

        confirmed_now = status == STATUS_CONFIRMED
        data.update({
            "confirm_method":     self._confirm_method if confirmed_now else None,
            "fetch_attempts":     self._attempts,
            "settled_seen_at":    _iso(self._settled_seen_at),
            "last_fetch_success": _iso(self._last_fetch_success),
            "last_fetch_attempt": _iso(self._last_fetch_attempt),
        })

        map_check = _map_check(
            [p for p in today_periods if _on_date(p, now.date())], self._price_window
        )
        data["map_check"] = map_check
        self._log_map_verdict(map_check)
        return data

    def _log_map_verdict(self, check: dict[str, Any]) -> None:
        verdict = check["verdict"]
        if verdict == "insufficient_data" or verdict == self._map_verdict_logged:
            return
        self._map_verdict_logged = verdict
        in_use = check["in_use"]
        if verdict == f"{in_use}_matches":
            _LOGGER.info(
                "USEP: MAP self-check — implied MAP (%s window) matches EMC's MAP "
                "over %d settled periods (mean error %.3f $/MWh)",
                in_use, check["rows"], check[f"mae_{in_use}"],
            )
        elif verdict in ("inclusive_matches", "preceding_matches"):
            _LOGGER.warning(
                "USEP: MAP self-check — EMC's MAP matches the %s window, but "
                "forecasts use the %s window. Please report this on GitHub "
                "(map_check attribute of USEP TPC Status).",
                verdict.split("_")[0], in_use,
            )
        else:
            _LOGGER.warning(
                "USEP: MAP self-check — %s (mean error inclusive %.2f, preceding "
                "%.2f $/MWh over %d periods). TPC forecasts may be off.",
                verdict, check["mae_inclusive"], check["mae_preceding"], check["rows"],
            )

    # ── HTTP ──────────────────────────────────────────────────────────────────

    async def _fetch_day(self, day: date) -> list[dict] | None:
        """Fetch a date's 48 periods, JSON-primary / CSV-fallback."""
        iso = day.isoformat()
        return await self._fetch_periods(
            json_url=ENDPOINT_JSON.format(date=iso),
            csv_url=ENDPOINT_CSV.format(date=iso),
            base_date=day,
            label="today",
        )

    async def _fetch_tomorrow(self, today: date) -> list[dict] | None:
        """Fetch the 72-period forecast (value=12) and keep tomorrow's 48 periods."""
        iso = today.isoformat()
        all_periods = await self._fetch_periods(
            json_url=ENDPOINT_JSON_TOMORROW.format(date=iso),
            csv_url=ENDPOINT_CSV_TOMORROW.format(date=iso),
            base_date=today,
            label="tomorrow",
        )
        if all_periods is None:
            return None
        tomorrow = today + timedelta(days=1)
        tomorrow_periods = [p for p in all_periods if _on_date(p, tomorrow)]
        _LOGGER.debug(
            "USEP: tomorrow forecast — %d tomorrow periods (of %d total in response)",
            len(tomorrow_periods), len(all_periods),
        )
        return tomorrow_periods or None

    async def _fetch_periods(
        self, json_url: str, csv_url: str, base_date: date, label: str,
    ) -> list[dict] | None:
        """Try the JSON endpoint first, fall back to CSV. None if both fail."""
        try:
            async with asyncio.timeout(HTTP_TIMEOUT_SECONDS):
                async with self._session.get(json_url, headers=REQUEST_HEADERS) as resp:
                    if resp.status == 200:
                        payload = await resp.json(content_type=None)
                        periods = _parse_json(payload, base_date, self._tz)
                        if periods:
                            _LOGGER.debug(
                                "USEP: JSON fetch (%s) OK — %d periods", label, len(periods)
                            )
                            return periods
                        _LOGGER.warning(
                            "USEP: JSON fetch (%s) returned empty payload — trying CSV", label
                        )
                    else:
                        _LOGGER.warning(
                            "USEP: JSON endpoint (%s) returned HTTP %s — trying CSV",
                            label, resp.status,
                        )
        except Exception as exc:  # noqa: BLE001 — any failure falls through to CSV
            _LOGGER.warning(
                "USEP: JSON fetch (%s) failed: %s — trying CSV", label, repr(exc)
            )

        try:
            async with asyncio.timeout(HTTP_TIMEOUT_SECONDS):
                async with self._session.get(csv_url, headers=REQUEST_HEADERS) as resp:
                    if resp.status != 200:
                        _LOGGER.warning(
                            "USEP: CSV endpoint (%s) returned HTTP %s", label, resp.status
                        )
                        return None
                    text = await resp.text()
            periods = _parse_csv(text, base_date, self._tz)
            if periods:
                _LOGGER.debug("USEP: CSV fetch (%s) OK — %d periods", label, len(periods))
                return periods
            _LOGGER.warning("USEP: CSV fetch (%s) returned no usable rows", label)
            return None
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error("USEP: CSV fetch (%s) failed: %s", label, repr(exc))
            return None


type USEPConfigEntry = ConfigEntry[USEPCoordinator]


# ── Small helpers ─────────────────────────────────────────────────────────────

def _period_start(now: datetime) -> datetime:
    return now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)


def _sort_key(p: dict) -> datetime:
    return p["period_dt"] or datetime.min.replace(tzinfo=dt_util.UTC)


def _on_date(p: dict, day: date) -> bool:
    return p.get("period_dt") is not None and p["period_dt"].date() == day


def _first_date(periods: list[dict]) -> date | None:
    dates = [p["period_dt"].date() for p in periods if p.get("period_dt")]
    return min(dates) if dates else None


def _find_current(periods: list[dict], now: datetime) -> dict | None:
    for p in periods:
        pdt = p.get("period_dt")
        if pdt is not None and pdt <= now < pdt + PERIOD:
            return p
    return None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# ── TPC (Temporary Price Cap) forecasting — pure functions, easy to unit-test ──

def _implied_map(
    target_dt: datetime,
    price_window: dict[datetime, float],
    include_target: bool = TPC_MAP_WINDOW_INCLUDES_TARGET,
) -> float | None:
    """
    Trailing 48-period moving average for target_dt from the rolling window.

    include_target=True  → periods t, t-1 … t-47 (the window ends at t)
    include_target=False → periods t-1 … t-48    (the 48 periods before t)

    Returns None if any slot is missing — callers fall back to carry-forward
    rather than average over a gap.
    """
    first = 0 if include_target else 1
    total = 0.0
    for i in range(first, first + TPC_MOVING_AVERAGE_PERIODS):
        value = price_window.get(target_dt - PERIOD * i)
        if value is None:
            return None
        total += value
    return round(total / TPC_MOVING_AVERAGE_PERIODS, 2)


def _apply_tpc(
    periods: list[dict],
    price_window: dict[datetime, float],
    last_mapt: float | None,
    last_tpc_applied: bool | None,
) -> tuple[list[dict], float | None, bool | None]:
    """
    Annotate each period (in chronological order) with:

      usep_raw       - the value exactly as returned by EMC (unchanged)
      usep_effective - the value used everywhere downstream
      implied_map    - EMC's own MAP for settled periods; our estimate otherwise
      mapt_used      - the MAPT used for this period's cap decision
      tpc_status     - "Capped" / "Not Capped" / "Unknown"
      tpc_method     - "confirmed" / "implied_map" / "carry_forward" / "none"

    `last_mapt` / `last_tpc_applied` carry the most recently confirmed MAPT
    and TPC Applied flag forward, across the list and across update cycles.
    """
    for p in periods:
        p["usep_raw"] = p["usep"]

        if not p["is_forecast"]:
            p["usep_effective"] = p["usep"]
            p["implied_map"] = p.get("map_value")
            p["mapt_used"] = p.get("mapt")
            if p.get("mapt") is not None:
                last_mapt = p["mapt"]
            if p.get("tpc_applied") is not None:
                last_tpc_applied = p["tpc_applied"]
            if p.get("tpc_applied") is True:
                p["tpc_status"] = "Capped"
            elif p.get("tpc_applied") is False:
                p["tpc_status"] = "Not Capped"
            else:
                p["tpc_status"] = "Unknown"
            p["tpc_method"] = "confirmed"
            continue

        implied = _implied_map(p["period_dt"], price_window) if p.get("period_dt") else None
        p["implied_map"] = implied

        if implied is not None and last_mapt is not None:
            tpc_now = implied > last_mapt
            p["mapt_used"] = last_mapt
            p["tpc_status"] = "Capped" if tpc_now else "Not Capped"
            p["usep_effective"] = min(p["usep"], last_mapt) if tpc_now else p["usep"]
            p["tpc_method"] = "implied_map"
        elif last_mapt is not None and last_tpc_applied is not None:
            p["mapt_used"] = last_mapt
            p["tpc_status"] = "Capped" if last_tpc_applied else "Not Capped"
            p["usep_effective"] = min(p["usep"], last_mapt) if last_tpc_applied else p["usep"]
            p["tpc_method"] = "carry_forward"
        else:
            p["mapt_used"] = None
            p["tpc_status"] = "Unknown"
            p["usep_effective"] = p["usep"]
            p["tpc_method"] = "none"

    return periods, last_mapt, last_tpc_applied


def _map_check(
    periods: list[dict], price_window: dict[datetime, float]
) -> dict[str, Any]:
    """
    Compare our implied MAP with EMC's published MAP for settled periods,
    for both window conventions. Pure function.
    """
    errors: dict[str, list[float]] = {"inclusive": [], "preceding": []}
    for p in periods:
        if p.get("is_forecast") or p.get("map_value") is None or p.get("period_dt") is None:
            continue
        inc = _implied_map(p["period_dt"], price_window, include_target=True)
        pre = _implied_map(p["period_dt"], price_window, include_target=False)
        if inc is None or pre is None:
            continue
        errors["inclusive"].append(abs(inc - p["map_value"]))
        errors["preceding"].append(abs(pre - p["map_value"]))

    rows = len(errors["inclusive"])
    result: dict[str, Any] = {
        "rows": rows,
        "in_use": "inclusive" if TPC_MAP_WINDOW_INCLUDES_TARGET else "preceding",
    }
    for name, errs in errors.items():
        result[f"mae_{name}"] = round(sum(errs) / rows, 3) if rows else None
        result[f"max_error_{name}"] = round(max(errs), 3) if rows else None

    if rows < MAP_CHECK_MIN_ROWS:
        verdict = "insufficient_data"
    else:
        mae_inc, mae_pre = result["mae_inclusive"], result["mae_preceding"]
        best_name, best, other = (
            ("inclusive", mae_inc, mae_pre) if mae_inc <= mae_pre
            else ("preceding", mae_pre, mae_inc)
        )
        if best > MAP_CHECK_MATCH_TOLERANCE:
            verdict = "neither_matches"
        elif other <= 2 * best + 0.01:
            verdict = "inconclusive"   # both fit about equally well (flat prices)
        else:
            verdict = f"{best_name}_matches"
    result["verdict"] = verdict
    return result


# ── Data processing (pure functions, easy to unit-test) ───────────────────────

def _process(periods: list[dict], now: datetime, status: str) -> dict[str, Any]:
    """
    Derive today's values from an augmented period list (see `_apply_tpc`).
    Only periods dated today are used; every aggregate uses `usep_effective`.
    """
    periods = sorted((p for p in periods if _on_date(p, now.date())), key=_sort_key)

    current = next_period = None
    for i, p in enumerate(periods):
        pdt = p["period_dt"]
        if pdt <= now < pdt + PERIOD:
            current = p
            if i + 1 < len(periods):
                next_period = periods[i + 1]
            break

    future = [p for p in periods if p["period_dt"] > now]
    remaining = ([current] if current else []) + future
    peak_forecast = max((p["usep_effective"] for p in remaining), default=None)
    peak_today = max((p["usep_effective"] for p in periods), default=None)

    lowest_today_row = min(periods, key=lambda p: p["usep_effective"]) if periods else None
    lowest_forecast_row = min(future, key=lambda p: p["usep_effective"]) if future else None

    chart_usep = [
        {"x": p["period_dt"].isoformat(), "y": round(p["usep_effective"], 2)}
        for p in periods if p.get("usep_effective") is not None
    ]
    chart_demand = [
        {"x": p["period_dt"].isoformat(), "y": round(p["demand"] or 0)} for p in periods
    ]
    chart_solar = [
        {"x": p["period_dt"].isoformat(), "y": round(p["solar"] or 0, 1)} for p in periods
    ]

    table = [
        {
            "period":     p["period"],
            "usep":       round(p["usep_effective"], 2),
            "usep_raw":   round(p["usep_raw"], 2) if p.get("usep_raw") is not None else None,
            "demand":     round(p["demand"]) if p.get("demand") is not None else None,
            "solar":      round(p["solar"], 1) if p.get("solar") is not None else None,
            "status":     "Forecast" if p.get("is_forecast") else "Settled",
            "tpc":        p.get("tpc_status"),
            "is_current": p is current,
        }
        for p in periods if p.get("usep_effective") is not None
    ]

    confirmed = status == STATUS_CONFIRMED
    current_settled = current is not None and not current.get("is_forecast", True)

    return {
        # ── Primary sensors ───────────────────────────────────────────────────
        "current_usep":           current["usep_effective"] if current else None,
        "current_usep_raw":       current["usep_raw"] if current else None,
        "next_usep":              next_period["usep_effective"] if next_period else None,
        "current_demand":         current["demand"] if current else None,
        "current_solar":          current["solar"] if current else None,
        "current_period":         current["period"] if current else None,
        "peak_usep_forecast":     peak_forecast,
        "peak_usep_today":        peak_today,
        "lowest_usep_today":        lowest_today_row["usep_effective"] if lowest_today_row else None,
        "lowest_usep_today_period": lowest_today_row["period"] if lowest_today_row else None,
        "lowest_usep_today_dt":     _iso(lowest_today_row["period_dt"]) if lowest_today_row else None,
        "lowest_forecast_usep":     lowest_forecast_row["usep_effective"] if lowest_forecast_row else None,
        "lowest_forecast_period":   lowest_forecast_row["period"] if lowest_forecast_row else None,
        "lowest_forecast_dt":       _iso(lowest_forecast_row["period_dt"]) if lowest_forecast_row else None,
        # ── TPC (Temporary Price Cap) ─────────────────────────────────────────
        "current_tpc_status":     current.get("tpc_status") if current else None,
        "current_tpc_method":     current.get("tpc_method") if current else None,
        "current_implied_map":    current.get("implied_map") if current else None,
        "current_mapt":           current.get("mapt_used") if current else None,
        # ── Status ────────────────────────────────────────────────────────────
        "data_status":         status,
        "data_confirmed":      confirmed,
        "current_settled":     current_settled,
        "current_is_forecast": not (confirmed and current_settled),
        # ── Chart + table ─────────────────────────────────────────────────────
        "chart_data_usep":   chart_usep,
        "chart_data_demand": chart_demand,
        "chart_data_solar":  chart_solar,
        "forecast_table":    table,
        # ── Metadata ──────────────────────────────────────────────────────────
        "last_updated":     now.isoformat(),
        "periods_total":    len(periods),
        "periods_forecast": len(future),
    }


def _process_tomorrow(periods: list[dict], now: datetime) -> dict[str, Any]:
    """
    Derive tomorrow-forecast values from the augmented tomorrow list.
    With no data (before noon, or the fetch failed) every value is
    None / False / empty so sensors degrade gracefully.
    """
    if not periods:
        return {
            "tomorrow_available":          False,
            "peak_usep_tomorrow":          None,
            "peak_usep_tomorrow_period":   None,
            "peak_usep_tomorrow_dt":       None,
            "lowest_usep_tomorrow":        None,
            "lowest_usep_tomorrow_period": None,
            "lowest_usep_tomorrow_dt":     None,
            "avg_usep_tomorrow":           None,
            "chart_data_usep_tomorrow":    [],
            "forecast_table_tomorrow":     [],
            "periods_tomorrow":            0,
        }

    periods = sorted(periods, key=_sort_key)
    peak_row = max(periods, key=lambda p: p["usep_effective"])
    lowest_row = min(periods, key=lambda p: p["usep_effective"])
    usep_values = [p["usep_effective"] for p in periods if p.get("usep_effective") is not None]
    avg_usep = round(sum(usep_values) / len(usep_values), 2) if usep_values else None

    chart_usep = [
        {"x": p["period_dt"].isoformat(), "y": round(p["usep_effective"], 2)}
        for p in periods if p.get("period_dt") and p.get("usep_effective") is not None
    ]
    table = [
        {
            "period":   p["period"],
            "usep":     round(p["usep_effective"], 2),
            "usep_raw": round(p["usep_raw"], 2) if p.get("usep_raw") is not None else None,
            "demand":   round(p["demand"]) if p.get("demand") is not None else None,
            "solar":    round(p["solar"], 1) if p.get("solar") is not None else None,
            "status":   "Forecast",   # tomorrow periods are always forecast
            "tpc":      p.get("tpc_status"),
        }
        for p in periods if p.get("usep_effective") is not None
    ]

    return {
        "tomorrow_available":          True,
        "peak_usep_tomorrow":          peak_row["usep_effective"],
        "peak_usep_tomorrow_period":   peak_row["period"],
        "peak_usep_tomorrow_dt":       _iso(peak_row["period_dt"]),
        "lowest_usep_tomorrow":        lowest_row["usep_effective"],
        "lowest_usep_tomorrow_period": lowest_row["period"],
        "lowest_usep_tomorrow_dt":     _iso(lowest_row["period_dt"]),
        "avg_usep_tomorrow":           avg_usep,
        "chart_data_usep_tomorrow":    chart_usep,
        "forecast_table_tomorrow":     table,
        "periods_tomorrow":            len(periods),
    }


# ── JSON parser ───────────────────────────────────────────────────────────────

def _parse_json(payload: Any, today: date, tz: tzinfo) -> list[dict]:
    """
    Parse the EMC /Get JSON response into period dicts.

    The API returns a list of objects with Date, Period, Demand, Solar, USEP,
    RUSEP and (with tpcValue=1) MAP, MAPT and "TPC Applied". Keys are looked
    up case- and space-insensitively so minor server-side renames don't
    break parsing.
    """
    if not isinstance(payload, list):
        if isinstance(payload, dict):
            for key in ("data", "Data", "result", "Result", "records"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if not isinstance(payload, list):
            _LOGGER.warning("USEP: JSON response has unexpected structure: %s", type(payload))
            return []

    periods = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        ikeys = {str(k).lower().replace(" ", ""): v for k, v in item.items()}
        usep = _to_float(ikeys.get("usep"))
        if usep is None:
            continue
        base_date = _parse_date(str(ikeys.get("date", "")).strip()) or today
        period = str(ikeys.get("period", "")).strip()
        rusep_raw = str(ikeys.get("rusep", "-")).strip()
        periods.append({
            "period":      period,
            "period_dt":   _period_to_dt(period, base_date, tz),
            "demand":      _to_float(ikeys.get("demand")),
            "solar":       _to_float(ikeys.get("solar")),
            "usep":        usep,
            "rusep":       _to_float(rusep_raw),
            "map_value":   _to_float(ikeys.get("map")),
            "mapt":        _to_float(ikeys.get("mapt")),
            "tpc_applied": _to_bool_yn(ikeys.get("tpcapplied")),
            "is_forecast": rusep_raw in ("-", "", "—", "null", "None"),
        })
    return periods


# ── CSV parser ────────────────────────────────────────────────────────────────

def _parse_csv(text: str, today: date, tz: tzinfo) -> list[dict]:
    """Parse the EMC /DataDownload CSV (comma-separated, one header row)."""
    reader = csv.reader(io.StringIO(text))
    periods = []
    header_done = False
    for row in reader:
        if not header_done:
            header_done = True
            continue
        if len(row) < 6:
            continue
        usep = _to_float(row[CSV_COL_USEP])
        if usep is None:
            continue
        base_date = _parse_date(_col(row, CSV_COL_DATE)) or today
        period = _col(row, CSV_COL_PERIOD)
        rusep = _col(row, CSV_COL_RUSEP)
        periods.append({
            "period":      period,
            "period_dt":   _period_to_dt(period, base_date, tz),
            "demand":      _to_float(row[CSV_COL_DEMAND]),
            "solar":       _to_float(row[CSV_COL_SOLAR]),
            "usep":        usep,
            "rusep":       _to_float(rusep),
            "map_value":   _to_float(_col(row, CSV_COL_MAP)),
            "mapt":        _to_float(_col(row, CSV_COL_MAPT)),
            "tpc_applied": _to_bool_yn(_col(row, CSV_COL_TPC_APPLIED)),
            "is_forecast": rusep in ("-", "", "—"),
        })
    return periods


def _col(row: list[str], i: int) -> str:
    """CSV cell i, unquoted and stripped; "-" when the row is shorter."""
    return row[i].strip().strip('"') if len(row) > i else "-"


# ── Utility functions ─────────────────────────────────────────────────────────

def _to_float(val: Any) -> float | None:
    """Safe float conversion; returns None for missing/dash values."""
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if s in ("-", "—", "", "null", "None", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_bool_yn(val: Any) -> bool | None:
    """Parse EMC's 'Yes'/'No' TPC Applied flag; blank/dash -> None (not yet known)."""
    if val is None:
        return None
    s = str(val).strip().strip('"').lower()
    if s in ("yes", "y", "true"):
        return True
    if s in ("no", "n", "false"):
        return False
    return None


def _period_to_dt(period: str, base_date: date, tz: tzinfo) -> datetime | None:
    """Convert '08:00-08:30' + date → timezone-aware datetime (period start)."""
    try:
        hh, mm = map(int, period.split("-")[0].strip().split(":"))
        return datetime(base_date.year, base_date.month, base_date.day, hh, mm, tzinfo=tz)
    except (ValueError, AttributeError, IndexError):
        return None


def _parse_date(raw: str) -> date | None:
    """Parse date strings like '9-May-26', '2026-05-09', '09/05/2026'."""
    for fmt in ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None
