# USEP — Singapore Electricity Price

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![GitHub release](https://img.shields.io/github/v/release/TheAlphaLion/ha-usep-sensor)](https://github.com/TheAlphaLion/ha-usep-sensor/releases)
[![Validate](https://github.com/TheAlphaLion/ha-usep-sensor/actions/workflows/validate.yaml/badge.svg)](https://github.com/TheAlphaLion/ha-usep-sensor/actions/workflows/validate.yaml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

<img src="logo.svg" alt="USEP Logo" width="100"/>

A Home Assistant custom integration that fetches **real-time and forecast Uniform Singapore Energy Price (USEP)** from the [Energy Market Company (EMC) NEMS Prices page](https://www.nems.emcsg.com/nems-prices) and integrates them as sensor entities.

Designed mainly for households on **SP Group's Wholesale Electricity Price plan** who want to automate load-shifting, battery charging, and appliance scheduling based on live price forecasts.

---

## What it does

EMC publishes all **48 half-hour USEP prices for the current day**: settled prices for past periods and forecast prices for future ones. After noon each day, EMC also publishes a **72-period forecast**. It covers today's remaining 24 periods (noon to midnight) plus all 48 periods of tomorrow (00:00 to 23:30). This integration polls both datasets and makes them available in Home Assistant, so you can:

- See the current, next, peak and cheapest forecast prices on a dashboard
- Plan ahead with tomorrow's peak, lowest and average forecast prices (available after noon)
- Build automations that trigger when prices are high (shift loads to a battery) or low (charge a battery, run a water heater)
- Pre-schedule battery charging for tomorrow's cheapest window the night before
- Show a full-day price table in Lovelace
- See forecast prices adjusted for EMC's **Temporary Price Cap** (see [below](#temporary-price-cap-tpc-awareness))

---

## Sensors created

All 16 sensors belong to one service device, **USEP — Singapore Electricity Price**. Home Assistant prefixes their entity IDs with the device name, so every ID starts with `sensor.usep_singapore_electricity_price_`.

### Today's sensors

| Entity ID | Description | Unit |
|---|---|---|
| `sensor.usep_singapore_electricity_price_usep_current` | USEP for the current half-hour period | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_next_period` | USEP for the next half-hour period | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_peak_forecast` | Highest USEP across the current and remaining periods today | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_peak_today` | Highest USEP across all 48 periods today (settled + forecast) | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_lowest_today` | Lowest USEP across all 48 periods today (settled + forecast) | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_lowest_forecast` | Lowest USEP among the remaining (future) periods only | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_tpc_status` | `Capped`, `Not Capped` or `Unknown` for the current period | — |
| `sensor.usep_singapore_electricity_price_grid_demand` | Current grid demand | MW |
| `sensor.usep_singapore_electricity_price_solar_generation` | Current solar generation | MW |
| `sensor.usep_singapore_electricity_price_usep_current_period` | Current period label, e.g. `08:00-08:30` | — |
| `sensor.usep_singapore_electricity_price_usep_data_status` | `confirmed`, `forecast_pending` or `stale` | — |
| `sensor.usep_singapore_electricity_price_usep_forecast_data` | Number of loaded periods; attributes hold the full table and chart data | — |

### Tomorrow's sensors *(available after 12:00 noon SGT)*

| Entity ID | Description | Unit |
|---|---|---|
| `sensor.usep_singapore_electricity_price_usep_peak_tomorrow` | Highest forecast USEP across tomorrow's 48 periods | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_lowest_tomorrow` | Lowest forecast USEP across tomorrow's 48 periods | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_average_tomorrow` | Average forecast USEP across tomorrow's 48 periods | $/MWh |
| `sensor.usep_singapore_electricity_price_usep_forecast_data_tomorrow` | Number of tomorrow periods loaded; attributes hold the table and chart data | — |

Tomorrow's sensors are `unknown` before noon. After noon they refresh every half hour along with today's data, because EMC keeps updating the forecast. At midnight tomorrow's data becomes today's, and the tomorrow sensors go back to `unknown` until the next noon.

### Key attributes

**`…_usep_current`**
```
current_period:       "15:30-16:00"
current_demand:       6931.86
current_solar:        825.78
current_is_forecast:  false      # true unless confirmed AND the current row is settled
current_settled:      true       # EMC has published this period
data_status:          "confirmed"
current_usep_raw:     176.72     # EMC's number before the TPC adjustment
current_tpc_status:   "Not Capped"
```

**`…_usep_data_status`**
```
data_confirmed:      true
confirm_method:      "settled"   # or "fallback" (see below), null when not confirmed
fetch_attempts:      1           # fetches in this period, including retries
settled_seen_at:     "2026-05-09T15:32:34+08:00"
last_fetch_success:  "2026-05-09T15:32:34+08:00"   # last time EMC returned data
last_fetch_attempt:  "2026-05-09T15:32:34+08:00"
last_updated:        "2026-05-09T15:32:34+08:00"   # last recalculation (also at :00/:30)
```

**`…_usep_lowest_forecast`**
```
lowest_forecast_period:  "22:00-22:30"
lowest_forecast_dt:      "2026-05-09T22:00:00+08:00"
```

**`…_usep_forecast_data`**
```
forecast_table:      [{period, usep, usep_raw, demand, solar, status, tpc, is_current}, ...]
chart_data_usep:     [{x: "2026-05-09T08:00:00+08:00", y: 176.72}, ...]
chart_data_demand:   [{x: ..., y: 6731}, ...]
chart_data_solar:    [{x: ..., y: 72.4}, ...]
periods_total:       48
periods_forecast:    32
last_updated:        "2026-05-09T08:02:34+08:00"
last_fetch_success:  "2026-05-09T08:02:34+08:00"
```
`usep` is the TPC-adjusted price that every sensor uses; `usep_raw` is EMC's published number.

**`…_usep_peak_tomorrow`** / **`…_usep_lowest_tomorrow`**
```
peak_usep_tomorrow_period:    "18:30-19:00"
peak_usep_tomorrow_dt:        "2026-05-10T18:30:00+08:00"
tomorrow_available:           true
```

**`…_usep_forecast_data_tomorrow`**
```
forecast_table_tomorrow:   [{period, usep, usep_raw, demand, solar, status, tpc}, ...]
chart_data_usep_tomorrow:  [{x: "2026-05-10T00:00:00+08:00", y: 142.50}, ...]
periods_tomorrow:          48
tomorrow_available:        true
```

The table and chart attributes are only for live dashboards: they are kept out of the recorder database, which keeps history small.

### `data_status` explained

| Time | What happens |
|---|---|
| `HH:00` and `HH:30` | The period pointer moves on using cached data (no web request). `data_status = forecast_pending` |
| `HH:02` and `HH:32` + random second | Fresh data is fetched from EMC. `data_status = confirmed` once EMC has published the current period |
| up to ~5 min later | If the fetch failed, or EMC hasn't published the current period yet, it retries after 30, 60, 90 and 120 s |
| After noon | The first successful fetch of each period also refreshes tomorrow's forecast |

The random second (10–55 s, fixed per HA instance at startup) spreads the load so everyone doesn't hit EMC at the same moment.

- **`confirmed`**: EMC has published the current period, and the price comes from that settled row (`confirm_method: settled`). If the last retry still shows the current period as a forecast, the status becomes `confirmed` anyway with `confirm_method: fallback` and `current_is_forecast: true`, and a warning is logged.
- **`forecast_pending`**: the current price is still EMC's forecast for this period.
- **`stale`**: no successful fetch for more than 35 minutes. The sensors keep showing the cached forecast; check the log and whether nems.emcsg.com is reachable.

Automations that should only act on real prices can require `data_status` to be `confirmed`.

If EMC is unreachable across midnight and there is no cached tomorrow forecast, today's sensors show `unknown` rather than yesterday's prices.

---

## Temporary Price Cap (TPC) awareness

Under EMC's Temporary Price Cap, USEP is published as `min(RUSEP, MAPT)` whenever **MAP** (the trailing 48-period moving average of the uncapped reference price, RUSEP) is above the threshold **MAPT**. EMC only fills in MAP, MAPT and "TPC Applied" for **settled** periods; for forecast periods those fields are blank. Two things follow:

- The current price can drop sharply between `HH:00`/`HH:30` (raw forecast) and `HH:02`/`HH:32` (settled, capped).
- Forecasts later in the day can show spikes in the thousands of $/MWh that the cap will never let through.

The integration therefore estimates whether the cap will apply to forecast periods:

1. **Implied MAP (primary).** It rebuilds the trailing 48-period average from a rolling price history. That history uses RUSEP for settled periods and the raw forecast for the rest. After a restart, one extra request fetches yesterday's prices to fill the history.
2. **Carry-forward (fallback).** While the history is incomplete, it reuses the last confirmed "TPC Applied" flag and MAPT. This lags by one period when the cap switches on or off.

Every period carries both `usep_raw` (EMC's number) and the TPC-aware `usep`, which is used by all sensors, the table and the chart. The `…_usep_tpc_status` sensor shows the current period's status. Its attributes include `current_tpc_method` (`confirmed` / `implied_map` / `carry_forward` / `none`).

### MAP self-check

Every settled period also carries EMC's own MAP. The integration recomputes that MAP from its price history in two ways and compares both with EMC's value:

- **inclusive**: the 48 periods ending with the period itself
- **preceding**: the 48 periods before it

The result is the `map_check` attribute of `…_usep_tpc_status`:

```
map_check:
  rows: 42                # settled periods compared today
  in_use: inclusive       # convention used for forecasts
  mae_inclusive: 0.004    # mean absolute error, $/MWh
  max_error_inclusive: 0.01
  mae_preceding: 0.731
  max_error_preceding: 2.3
  verdict: inclusive_matches
```

| `verdict` | Meaning |
|---|---|
| `inclusive_matches` or `preceding_matches` | One convention reproduces EMC's MAP |
| `inconclusive` | Both fit about equally well (very flat prices) |
| `neither_matches` | Neither does, so forecast cap predictions may be off |
| `insufficient_data` | Fewer than 12 settled periods to compare yet |

A one-line log message reports the verdict. If EMC turns out to use the other convention, or neither, please open an issue with the `map_check` values.

---

## Installation

Requires Home Assistant **2025.1** or newer.

### Via HACS (recommended)

1. In HA: **HACS → Integrations → ⋮ → Custom repositories**
2. Add URL: `https://github.com/TheAlphaLion/ha-usep-sensor`
3. Category: **Integration** → Add
4. Find **USEP — Singapore Electricity Price** → Install
5. Restart Home Assistant

### Manual

1. Download the latest release from [GitHub Releases](https://github.com/TheAlphaLion/ha-usep-sensor/releases)
2. Copy the `custom_components/usep/` folder, including its `translations/` subfolder, into your HA `config/custom_components/` directory
3. Restart Home Assistant

---

## Setup

1. **Settings → Devices & Services → + Add Integration**
2. Search for **USEP**
3. Click Submit — no configuration needed
4. All 16 sensors appear under the device "USEP — Singapore Electricity Price"

If EMC can't be reached during setup, Home Assistant shows the integration as "Retrying setup" and tries again automatically.

---

## Example automations

These examples trigger when `data_status` becomes `confirmed` and check the price in a condition. A price trigger on its own fires only when the price *crosses* a level. If that happens at `:00` while the status is still `forecast_pending`, the automation never runs for that period.

### Notify when the confirmed price is high
```yaml
alias: "USEP — high price alert"
triggers:
  - trigger: state
    entity_id: sensor.usep_singapore_electricity_price_usep_data_status
    to: confirmed
conditions:
  - condition: numeric_state
    entity_id: sensor.usep_singapore_electricity_price_usep_current
    above: 300
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "⚡ High USEP"
      message: >-
        Current price is
        {{ states('sensor.usep_singapore_electricity_price_usep_current') }} $/MWh
```

### Charge a battery in the cheapest period of the day

Use `…_usep_lowest_today` (not `…_usep_lowest_forecast`) for this. `lowest_today` looks at all 48 periods, so it finds the true daily minimum even if that period has already passed. `lowest_forecast` only looks at the remaining periods. If the cheapest period was at noon and it is now 11 pm, it would return the cheapest of the few periods left, which could be expensive.

```yaml
alias: "USEP — charge in the cheapest period"
triggers:
  - trigger: state
    entity_id: sensor.usep_singapore_electricity_price_usep_data_status
    to: confirmed
conditions:
  - condition: template
    value_template: >
      {{ states('sensor.usep_singapore_electricity_price_usep_current') | float(999)
         <= states('sensor.usep_singapore_electricity_price_usep_lowest_today') | float(0) + 1 }}
  - condition: numeric_state
    entity_id: sensor.usep_singapore_electricity_price_usep_current
    below: 160              # only charge if the price is actually low
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.your_battery_charger
```

`float(999)` on the current price means an unavailable sensor never looks cheap.

### Tomorrow's cheapest window, the night before

```yaml
alias: "USEP — tomorrow's cheapest period"
triggers:
  - trigger: time
    at: "21:00:00"
conditions:
  - condition: template
    value_template: >
      {{ state_attr('sensor.usep_singapore_electricity_price_usep_lowest_tomorrow',
                    'tomorrow_available') }}
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "🔋 Tomorrow's cheapest period"
      message: >-
        Lowest tomorrow:
        {{ states('sensor.usep_singapore_electricity_price_usep_lowest_tomorrow') }} $/MWh at
        {{ state_attr('sensor.usep_singapore_electricity_price_usep_lowest_tomorrow', 'lowest_usep_tomorrow_period') }}.
        Peak tomorrow:
        {{ states('sensor.usep_singapore_electricity_price_usep_peak_tomorrow') }} $/MWh.
```

---

## Lovelace dashboard

[`examples/dashboard.yaml`](examples/dashboard.yaml) is an example dashboard made only of built-in cards: an entities list, a 24-hour history graph and a colour-coded table of all 48 periods. It needs no custom cards. The colours come from four `input_number` threshold helpers, listed at the top of the file.

To use it:
1. Create the four helpers (**Settings → Devices & Services → Helpers**)
2. Create a new dashboard in HA
3. Edit → Raw configuration editor → paste the contents of `examples/dashboard.yaml`

---

## Data source & caveats

- Data comes from EMC's public [NEMS Prices page](https://www.nems.emcsg.com/nems-prices), the same source you see when you open that page in a browser
- Prices are **provisional** and subject to revision up to D+6 business days
- Future-period prices are **forecasts** that can shift significantly, especially before gate closure (~30 min before the period starts)
- This integration uses EMC's public-facing web endpoints, not the paid NEMS API subscription. EMC may change these endpoints without notice. If the integration stops working, check [GitHub Issues](https://github.com/TheAlphaLion/ha-usep-sensor/issues)

---

## ⚠️ Disclaimer

**Terms of use:** EMC's [Terms and Conditions](https://www.emcsg.com/termsandconditions) state that data from their website is provided for **personal and non-commercial use only**, and that all price data and materials are copyright of EMC. This integration accesses the same public endpoints used by the NEMS Prices webpage.

By installing and using this integration, you agree that:

- You are solely responsible for ensuring your use complies with EMC's Terms and Conditions and any applicable laws
- This integration is intended for **personal, non-commercial home automation use only**
- The author(s) of this integration accept **no responsibility or liability** for any consequences arising from its use, including but not limited to: breach of EMC's Terms of Use, incorrect or delayed price data, financial decisions made based on this data, or any disruption to your home systems or appliances
- **This is not financial or energy trading advice.** USEP prices shown are indicative and provisional only

If you are uncertain whether your use is permitted, consult EMC's Terms and Conditions directly or contact EMC at their [official website](https://www.emcsg.com).

EMC offers a [paid data subscription service](https://www.emcsg.com/datasubscription) for those requiring a formally licensed, reliable data feed.

---

## AI attribution

This integration was developed with the assistance of [Claude AI](https://claude.ai) (Anthropic). The code was written, tested, and published by [@TheAlphaLion](https://github.com/TheAlphaLion).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Integration not found in Add Integration | Check that `config/custom_components/usep/` contains the integration's files (including `translations/`) and HA was fully restarted |
| Integration shows "Retrying setup" | EMC couldn't be reached. HA keeps retrying; check **Settings → System → Logs** for "usep" |
| `data_status` is `stale` | No successful fetch for 35+ minutes — check the logs and whether nems.emcsg.com is reachable |
| `data_status` stuck on `forecast_pending` | Fetches succeed but EMC hasn't published the current period yet; after ~5 min it confirms with `confirm_method: fallback`. Check the logs |
| `confirm_method` is often `fallback` | EMC is publishing late, or its format changed. Please open an issue |
| Tomorrow sensors are `unknown` after noon | The tomorrow fetch failed. It retries with each period's fetch; check the logs for "tomorrow" |
| `map_check` verdict isn't `inclusive_matches` | See [MAP self-check](#map-self-check) — please open an issue with the attribute values |
| The integration page shows "icon not available" | The icon needs Home Assistant 2026.3 or newer. After updating, restart Home Assistant and refresh the page |

---

## Security

This integration fetches read-only public data from nems.emcsg.com over HTTPS with full TLS certificate validation, using Home Assistant's shared HTTP session. No credentials, API keys, or user input are involved.

Notes for the security-conscious:
- **Dependencies:** none beyond Home Assistant itself (`requirements` in `manifest.json` is empty).
- **MIME validation:** the JSON endpoint is read with `content_type=None` to tolerate EMC's inconsistent response headers.
- **Price data integrity:** USEP data is used as-is from EMC with no signature verification. If you use it to drive battery charge/discharge automations, a man-in-the-middle substituting manipulated prices is theoretically possible, though TLS makes it unlikely in practice.
- **Polite polling:** each HA instance polls at a random second (`:02:xx` / `:32:xx`). Retries are capped at four per period, and the 15-second request timeout bounds every call.

---

## Development

Tests run against a real Home Assistant test instance, using [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and synthetic EMC data:

```bash
pip install -r requirements_test.txt
pytest
```

GitHub Actions (`.github/workflows/validate.yaml`) runs these tests plus `hassfest`, HACS validation and a check for leftover template placeholders on every push and pull request.

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

---

## Contributing

Pull requests welcome. Please open an issue first for any significant changes.

---

## License

MIT — see [LICENSE](LICENSE).

Data sourced from the Energy Market Company (EMC) of Singapore under their standard public terms of use.
