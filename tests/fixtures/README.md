# Fixtures

Real responses captured read-only from m4 on 2026-11-30 ~09:20 PST (TAIEX and FMTQIK responses captured 2026-12-02 ~02:20 UTC) (Taiwan market closed; TWSE latest day 2026-11-27,
TPEx 2026-11-30), trimmed to the demo tickers. Field names, string formats (ROC dates such as `1151127` and `115/11/02`,
thousands separators, padded names) are exactly as served.

| File | Endpoint |
|---|---|
| `taiex_mi_5mins_hist_202611.json` | `https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=20261101&response=json` (captured 2026-12-02 ~02:20 UTC on m4; first 3 rows kept) |
| `taiex_mi_5mins_hist_future.json` | Same endpoint, future-date response |
| `twse_fmtqik_202611.json` | `https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date=20261101&response=json` (captured 2026-12-02 ~02:20 UTC on m4; first 3 rows kept) |
| `twse_stock_day_all.json` | `https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL` (filtered to 0050, 2317, 2330, 2454) |
| `twse_bwibbu_all.json` | `https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL` (filtered; ETFs such as 0050 are absent upstream) |
| `twse_stock_day_2330_202611.json` | `https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date=20261101&stockNo=2330` |
| `twse_t86_20261127.json` | `https://www.twse.com.tw/rwd/zh/fund/T86?date=20261127&selectType=ALLBUT0999&response=json` (rows filtered, `notes` dropped) |
| `twse_mis_20261130.json` | `https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw\|tse_2317.tw\|otc_6488.tw&json=1&delay=0` |
| `twse_mis_20261201_intraday.json` | `https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw\|tse_2317.tw\|tse_2454.tw\|tse_0050.tw\|otc_6488.tw&json=1&delay=0` (captured 2026-12-01T01:47:12Z on m4, market open; every `z` is `-`) |
| `tpex_daily_close.json` | `https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes` (filtered to 6488, 5347) |
| `finmind_2330_202611.json` | `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id=2330&start_date=2026-11-02&end_date=2026-11-27` (no token) |
