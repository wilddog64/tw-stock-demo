# Data model

## Postgres tables (`sql/schema.sql`)

Database `stockdemo`, user `stockdemo`, Service `stock-demo-pg:5432`.

| Table | Primary key | Columns |
|---|---|---|
| `daily_bar` | `(code, trade_date)` | `open`, `high`, `low`, `close` (numeric), `volume`, `value`, `trades` (bigint), `source` (`twse`, `tpex`, `finmind`) |
| `valuation` | `(code, trade_date)` | `pe`, `dividend_yield`, `pb` (numeric, nullable) |
| `inst_flow` | `(code, trade_date)` | `foreign_net`, `trust_net`, `dealer_net`, `total_net` (bigint, shares) |
| `ticker` | `code` | `name`, `market` (`tse` or `otc`) |

`sql/load.sql` copies each CSV into a temporary staging table, then `INSERT … ON CONFLICT DO UPDATE`, so loading the
same files again changes nothing. For `ticker`, an incoming name equal to the code (what backfill writes, since it has
no name source) keeps the existing real name.

`grafana_ro` is the Grafana database role: SELECT only, read-only by default, with a 30 s statement timeout and a five-connection limit.

## CSV files (exporter output)

| File | Header |
|---|---|
| `bars.csv` | `code,trade_date,open,high,low,close,volume,value,trades,source` |
| `valuation.csv` | `code,trade_date,pe,dividend_yield,pb` |
| `flows.csv` | `code,trade_date,foreign_net,trust_net,dealer_net,total_net` |
| `tickers.csv` | `code,name,market` |

Dates are ISO (`2026-11-27`). An empty field means no value. Backfill writes `valuation.csv` and `flows.csv` with the
header only.

## Prometheus metrics (`GET /metrics` on port 8000)

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `tw_stock_last_price` | gauge | `code`, `market` | top-level last trade (`z`), nested last trade (`trade.z`), bid/ask midpoint, one side at a limit lock, or last known price |
| `tw_stock_prev_close` | gauge | `code`, `market` | previous close (`y`) |
| `tw_stock_change_percent` | gauge | `code`, `market` | `(last price − prev) / prev × 100`; follows the reported last price and is absent when no price is known |
| `tw_stock_quote_timestamp_seconds` | gauge | `code`, `market` | quote time (`tlong` / 1000); absent when `tlong` is empty or ≤ 0 |
| `tw_stock_poll_errors_total` | counter | — | failed MIS polls |
| `tw_stock_market_open` | gauge | — | 1 during Mon–Fri 09:00–13:35 Asia/Taipei, else 0 |

`GET /healthz` returns 200.

## Dashboard (`dashboards/tw-stock-demo.json`)

Variable `code` (`SELECT code FROM ticker ORDER BY code`). Postgres panels quote it with `${code:sqlstring}`.

| Panel | Type | Source |
|---|---|---|
| K-line and volume | candlestick | `daily_bar` with MA5, MA20, MA60 (window averages over `close`) |
| Institutional net flows | time series (bars) | `inst_flow`: foreign, trust, dealer |
| Valuation | table | latest `valuation` row per code |
| Last price, Change percent | stat | `tw_stock_last_price`, `tw_stock_change_percent` for `$code` |
| Market open | stat | `tw_stock_market_open` |

Datasources are referenced by uid only: `tw-stock-pg` (Postgres) and `prometheus`.
