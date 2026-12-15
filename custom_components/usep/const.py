"""Constants for the USEP integration."""

DOMAIN = "usep"
ATTRIBUTION = "Data provided by Energy Market Company (EMC), Singapore"

# ── API endpoints (discovered via Chrome DevTools XHR on nems.emcsg.com/nems-prices) ──
BASE_URL = "https://www.nems.emcsg.com/api/sitecore/DataSync"

# Primary: live JSON used by the website chart — returns all 48 periods for the date
ENDPOINT_JSON = f"{BASE_URL}/Get?value=10&fromDate={{date}}&toDate={{date}}&tpcValue=1"

# Fallback: public CSV download (comma-separated, one header row) — same data as the JSON
ENDPOINT_CSV = f"{BASE_URL}/DataDownload?value=10&fromDate={{date}}&toDate={{date}}&tpcValue=1"

# 72-period forecast (value=12) — available after 12:00 noon SGT each day.
# Returns 72 rows: today's last 24 periods (12:00–23:30) followed by all 48 of
# tomorrow's periods (00:00–23:30). The coordinator keeps only tomorrow's 48.
# Uses the same date parameter as the today endpoints (fetched on today's date).
ENDPOINT_JSON_TOMORROW = f"{BASE_URL}/Get?value=12&fromDate={{date}}&toDate={{date}}&tpcValue=1"
ENDPOINT_CSV_TOMORROW  = f"{BASE_URL}/DataDownload?value=12&fromDate={{date}}&toDate={{date}}&tpcValue=1"

# Hour after which the tomorrow forecast becomes available (SGT, 24-hour)
TOMORROW_FORECAST_AVAILABLE_HOUR = 12

# CSV column indices (0-based, after skipping header row)
CSV_COL_DATE        = 0
CSV_COL_PERIOD      = 1
CSV_COL_DEMAND      = 2
CSV_COL_SOLAR       = 3
CSV_COL_USEP        = 5
CSV_COL_RUSEP       = 8    # blank / "-" for forecast periods; populated for settled periods
CSV_COL_MAP         = 9    # Moving Average Price — blank for forecast periods
CSV_COL_MAPT        = 10   # MAP Threshold — blank for forecast periods, ~constant otherwise
CSV_COL_TPC_APPLIED = 11   # "Yes"/"No" — blank for forecast periods

# ── Fetch schedule ─────────────────────────────────────────────────────────────
# Scheduled confirmed fetch: HH:02:SS and HH:32:SS (SS random 10–55 per instance)
CONFIRMED_FETCH_MINUTES = (2, 32)
CONFIRMED_FETCH_OFFSET_MINUTES = 2
# Per-request timeout (seconds). JSON and CSV are each tried once per fetch.
HTTP_TIMEOUT_SECONDS = 15
# If a fetch fails, or succeeds but EMC hasn't published the current period yet,
# retry after these delays (seconds, measured from the previous attempt).
# 30 + 60 + 90 + 120 s → the last retry lands about 5 minutes after :02/:32.
SETTLE_RETRY_DELAYS = (30, 60, 90, 120)
# No successful fetch for this long → data_status becomes "stale"
STALE_AFTER_MINUTES = 35

# ── data_status values ─────────────────────────────────────────────────────────
STATUS_CONFIRMED = "confirmed"
STATUS_FORECAST_PENDING = "forecast_pending"
STATUS_STALE = "stale"

# ── Temporary Price Cap (TPC) forecasting ──────────────────────────────────────
# EMC's TPC mechanism caps published USEP to MAPT whenever MAP (the trailing
# 24-hour / 48-period moving average of the *uncapped* reference price) is
# above MAPT. MAP/MAPT/TPC Applied are only populated for settled periods, so
# forecast periods are annotated with an *implied* MAP computed from a rolling
# price window (see coordinator.py `_apply_tpc` / `_implied_map`).
TPC_MOVING_AVERAGE_PERIODS = 48   # 24 hours of half-hour periods
# Whether the 48-period window for period t includes t itself (t, t-1 … t-47)
# or only the 48 periods before it (t-1 … t-48). The MAP self-check
# (`map_check` attribute on "USEP TPC Status") reports which one matches
# EMC's own published MAP — flip this if it says "preceding_matches".
TPC_MAP_WINDOW_INCLUDES_TARGET = True
# Rolling-buffer retention. 50 h keeps all of yesterday, so every settled
# period of today can be checked against EMC's MAP.
TPC_PRICE_WINDOW_MAX_AGE_HOURS = 50
# MAP self-check: minimum rows before giving a verdict, and the mean absolute
# error ($/MWh) below which a window convention counts as "matching".
MAP_CHECK_MIN_ROWS = 12
MAP_CHECK_MATCH_TOLERANCE = 0.5

# Units
UNIT_MWH = "$/MWh"
UNIT_MW  = "MW"

# Timezone
SG_TIMEZONE = "Asia/Singapore"

# HTTP headers — mimic a browser so the EMC server accepts the request
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.nems.emcsg.com/nems-prices",
    "Accept": "application/json, text/plain, */*",
}
