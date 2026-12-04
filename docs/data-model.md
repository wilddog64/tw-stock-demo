# Data model

## Postgres tables (`sql/schema.sql`)

Database `stockdemo`, user `stockdemo`, Service `stock-demo-pg:5432`.

| Table | Primary key | Columns |
|---|---|---|
| `index_bar` | `(code, trade_date)` | TAIEX `open`, `high`, `low`, `close` (index points); nullable `volume`, `value`, `trades` (FMTQIK turnover); `source` |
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
| `index.csv` | `code,trade_date,open,high,low,close,volume,value,trades,source` |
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

Dashboard uid is `tw-stock-demo`, with a default range of the last 6 months, timezone `Asia/Taipei` (the time picker shows it as CST, which here means Taipei time, UTC+8; the dashboard and the time-axis panels say so in their descriptions), and a shared
crosshair (not shared by the six ECharts plugin panels). Variable `code` uses `SELECT code || CASE WHEN name <> code THEN ' ' || name ELSE '' END AS __text, code AS
__value FROM ticker ORDER BY code`; it shows a code with its Chinese name after the daily job writes names, and the
bare code before then. Postgres panels quote the selected value with `${code:sqlstring}`.

| Panel | Type | Source |
|---|---|---|
| TAIEX 加權指數 | Business Charts / ECharts | `index_bar`; index points, MA5/10/20/60, independent of picker |
| TAIEX turnover (億元) | Business Charts / ECharts bars | `index_bar`; market turnover in 100 million NT$, can lag the index bar by one daily run |
| K-line | Business Charts / ECharts | `daily_bar`; title shows the selected code; Taiwan colors (red up, green down) and MA5, MA10, MA20, MA60 lines from window averages over `close`; each MA line starts once its window is full (MA60 from the 60th stored bar) |
| Volume (張) | Business Charts / ECharts bars | `daily_bar`; in 張 (1,000 shares), red on up days, green on down days, with flat days counted as up; 4–7 even y-axis labels (for example 45,000) |
| Period high/low | K-line markers | The K-line script marks the earliest period high and low in the visible range. |
| Institutional net flows | time series (bars) | `inst_flow`: foreign, trust, dealer; numbers with thousands separators in the viewer's browser locale (for example 45,000,000) |
| Valuation | table | Latest `valuation` row for every code, labelled `code name` from `ticker` (as the picker), date as MM/DD, independent of the picker; headers Code, Date, P/E, Yield (shown in %), P/B |
| Last price | stat | Instant query: newest `tw_stock_last_price` sample per code within the last 3 days, merged across poller pods; shown in NT$ |
| Change percent | stat | Instant query: newest `tw_stock_change_percent` sample per code within the last 3 days, merged across poller pods; green below 0, red above 0, neutral text colour at exactly 0 (unchanged) |
| Market open | stat | `tw_stock_market_open` (Open / Closed) |
| 均線趨勢 (MA20) | table | All stored stock bars plus TAIEX (first); compares close with the unrounded 20-bar average and compares MA20 with 5 trading days earlier. Signals need 25 bars: 偏多 above a rising MA20, 偏空 below a falling MA20, otherwise 整理; fewer bars show 資料不足. The Date column shows MM/DD; Code stays in view while the table scrolls sideways on a phone. A code removed from `STOCKDEMO_TICKERS` keeps a stale row, visible by its Date. |
| 均線趨勢 ${code:text} | stat | Selected stock MA20 signal using the same 25-bar rule. |


Institutional net flows start with the first daily run; the backfill loads prices only.

Datasources are referenced by uid only: `tw-stock-pg` (Postgres) and `prometheus`.

## Share dashboard (`dashboards/tw-stock-taiex.json`)

| Panel | Content |
|---|---|
| 1 | TAIEX daily K-line from `index_bar` |
| 2 | TAIEX turnover from `index_bar` (may lag one daily run) |
| 3 | Five-line MA5 explanation over stored TAIEX rows: signal, price vs MA5, MA5 direction and moved-out close, reason, and matching-case history; distinguishes 偏多, 偏空, 回檔, 反彈, and 不明 |
| 4 | Ten latest stored trading days with MA5 readings; dates as MM/DD; the date stays in view on a phone |
| 5 | Six TAIEX signals plus 整理（回檔） and 整理（反彈） rows, with historical next-day hit rates in 隔日上漲 / 隔日下跌 columns that wrap on narrow screens. MA5 uses 5 closes; MA20 uses 20; direction compares consecutive MA5 values; price/volume compares today's turnover with the prior five-day mean; KD(9,3,3) uses the 9-row stochastic range with 3-period smoothing; RSI uses Wilder's 14-period method. Each side displays a rate only after 30 counted days; the 合計 row shows the market baseline. |
