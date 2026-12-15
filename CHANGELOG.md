# Changelog

## v1.0.9 — Reliability and housekeeping

**Changed**
- `data_status: confirmed` now means that EMC has published the current period. In 1.0.8 it only meant that the request had succeeded. If the `:02`/`:32` fetch fails, or the current period is still a forecast, the integration retries after 30, 60, 90 and 120 s. If the period is still unpublished after the last retry, the status becomes `confirmed` anyway (the 1.0.8 behaviour). It then carries `confirm_method: fallback` and `current_is_forecast: true`, and a warning is logged.
- New `data_status` value `stale`: no successful fetch for more than 35 minutes.
- Today's sensors only use today's periods. During an outage across midnight with no cached tomorrow forecast, they show `unknown` instead of yesterday's prices.
- If EMC can't be reached during setup, Home Assistant retries setup with backoff. Before, the entry loaded with every sensor unavailable for up to 30 minutes. Setup with EMC down now waits on 2 requests instead of 6.
- Yesterday's prices (for the TPC moving average) are only fetched after a successful fetch, and only when missing.
- Tomorrow's forecast is fetched once per period (after noon), not again on retries.
- The fetch schedule follows SGT period boundaries whatever time zone Home Assistant is set to.

**Added**
- MAP self-check: the `map_check` attribute on *USEP TPC Status* compares the implied MAP with EMC's published MAP for every settled period. It compares both window conventions and gives a verdict.
- New attributes:
  - *USEP Data Status*: `current_settled`, `confirm_method`, `fetch_attempts`, `settled_seen_at`, `last_fetch_success` and `last_fetch_attempt`
  - *USEP Current*: `current_settled`
  - *USEP Forecast Data*: `last_fetch_success`
- A setup dialog text, and a single-instance guard (`single_config_entry`).
- The integration's icon, made from `logo.svg`. Home Assistant 2026.3 and newer show it on the integrations page instead of "icon not available". The files are in `custom_components/usep/brand/`.
- A test suite (pytest-homeassistant-custom-component) and GitHub Actions: tests, hassfest, HACS validation and a placeholder check.

**Fixed**
- Removed the "Detected blocking call to open … inside the event loop" warning caused by `pytz`. The integration now uses Home Assistant's time-zone helper, and `pytz` is no longer required.
- Replaced `async_timeout`, which was never declared as a requirement, with `asyncio.timeout`. `requirements` in `manifest.json` is now empty.
- All requests now go through Home Assistant's shared HTTP session instead of a new session per request.
- The chart and table attributes are no longer written to the recorder. That was ~13 KB per write, ~96 times a day; the largest attribute set recorded is now ~0.4 KB.
- Coordinator shutdown now runs Home Assistant's own cleanup, and a pending retry is cancelled on unload.
- `codeowners` placeholder → `@TheAlphaLion`.
- `const.py` comment on the 72-period endpoint (today's last 24 + tomorrow's 48).
- README:
  - correct entity IDs and sensor count (16)
  - TPC section added
  - current automation syntax in the examples
  - no ApexCharts requirement

**Notes for upgrading**
- Requires Home Assistant 2025.1 or newer.
- Automations that check `data_status == "forecast_pending"` may also want to handle `stale`.
- The example dashboard footer now shows `last_fetch_success`. `last_updated` is the last recalculation, which also happens from cache at `:00`/`:30`.

## v1.0.8 — Temporary Price Cap (TPC) awareness

**Added**
- Forecast periods are capped in line with EMC's `min(RUSEP, MAPT)` rule whenever the underlying price is predicted to stay above MAPT. The prediction uses an implied 48-period moving average, with automatic carry-forward fallback when the trailing 24 h window isn't available yet.
- One-time startup backfill of yesterday's settled prices, so the moving-average window is accurate from boot.
- New `sensor.usep_tpc_status` (`Capped` / `Not Capped` / `Unknown`) with `current_usep_raw`, `current_implied_map`, `current_mapt` and `current_tpc_method` attributes.
- `current_usep_raw` / `current_tpc_status` added to *USEP Current*'s attributes.
- `usep_raw` and `tpc` columns added to `forecast_table` and `forecast_table_tomorrow`.

**Changed**
- All aggregates that used the raw forecast USEP now use the TPC-adjusted price. That covers current, next, peaks, lowest, the chart and the tomorrow equivalents.

**Fixed**
- The dashboard no longer shows multi-thousand-$/MWh forecast spikes for periods that will settle at the MAPT ceiling.

## v1.0.7

**Fixed**
- Midnight rollover: cached tomorrow periods are promoted to today right at 00:00, and the tomorrow cache is cleared.
- `data_status: confirmed` is tied to an actual successful fetch instead of being set unconditionally.

## Earlier versions

- v1.0.4–v1.0.6 added the tomorrow forecast (72-period endpoint) and its four sensors, refreshed every half hour after noon.
- They also filled `next_usep` from tomorrow's data at 23:30, and promoted tomorrow's data during overnight EMC outages.
- v1.0.0 was the first release: today's 48-period prices with JSON-primary / CSV-fallback fetching, the `:00`/`:02` schedule and `data_status`.
