# Data sources

All sources are public and need no account. Responses were captured on 2026-11-30, 2026-12-02 and 2026-12-06 (see `tests/fixtures/README.md`);
the parsers are written against those exact formats.

| Source | Endpoint | Used for | Official? |
|---|---|---|---|
| TWSE OpenAPI `STOCK_DAY_ALL` | `https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL` | daily OHLCV for every listed stock, latest trade date, company names | yes (open data) |
| TWSE OpenAPI `BWIBBU_ALL` | `https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL` | P/E, dividend yield, P/B | yes |
| TWSE `T86` | `https://www.twse.com.tw/rwd/zh/fund/T86?date=YYYYMMDD&selectType=ALLBUT0999&response=json` | institutional net buy/sell (shares) | yes (website JSON) |
| TWSE `MI_5MINS_HIST` | `https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=YYYYMM01&response=json` | monthly TAIEX OHLC index points | yes (website JSON) |
| TWSE `FMTQIK` | `https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date=YYYYMM01&response=json` | monthly market turnover in NT$ | yes (website JSON) |
| TWSE `STOCK_DAY` | `https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date=YYYYMM01&stockNo=CODE` | one stock, one month of daily bars (backfill) | yes (website JSON) |
| TPEx OpenAPI | `https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes` | daily close for OTC stocks, company names | yes (open data) |
| TPEx valuation | `https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis` | OTC P/E, dividend yield, P/B; latest day only, ROC dates | yes (open data) |
| TPEx institutional trading | `https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading` | OTC institutional net buy/sell in shares; latest day only, ROC dates | yes (open data) |
| TWSE MIS | `https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw\|otc_6488.tw&json=1&delay=0` | delayed live quotes | **unofficial** |
| FinMind | `https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id=CODE&start_date=…&end_date=…` | backfill fallback | third party, rate-limited |

## Format quirks the parsers handle

- **ROC calendar dates.** TWSE and TPEx use the Minguo year (Gregorian − 1911): `1151127` and `115/11/02` mean
  2026-11-27 and 2026-11-02.
- **Numbers as strings** with thousands separators (`"41,165,068"`), padding, and placeholders: `--`, `-`, empty, or an
  `X` prefix all mean "no value". Prices are kept as `Decimal`, never float.
- **No-trade days** have `--` prices; those bars are dropped, not stored with nulls.
- **ETFs** (such as 0050) are absent from `BWIBBU_ALL`, so they have no valuation rows.
- **T86 columns:** foreign net = column 4 (foreign investors excluding foreign dealers) + column 7 (foreign dealers);
  trust = 10; dealers = 11; total = 18. The four add up to the total.
- **TPEx flows keys:** foreign net uses `ForeignInvestorsInclude MainlandAreaInvestors-Difference` (including foreign dealers); trust uses `SecuritiesInvestmentTrustCompanies-Difference`, dealers use `Dealers-Difference`, and total uses `TotalDifference`. Other keys have irregular spaces and spellings.
- **MIS fields:** `z` = top-level last trade price (`-` on every snapshot that is not a trade), `trade` = last trade
  object (`t`, `v`, `z`), `y` = previous close, `tlong` = quote time in ms. `b` and `a` contain `_`-separated best
  bids and asks, best first. The poller uses top-level `z` → nested `trade.z` → midpoint → one side → kept price;
  `pz` remains unused.
- **Publishing times:** TWSE data is available by 15:30 Taipei. TPEx weekday captures found flows by 08:00 UTC Tuesday and valuation by 10:00 UTC Tuesday; both appeared by 12:00 UTC Monday. The CronJob runs at 12:30 UTC (20:30 Taipei), after the latest observed publication with 30 minutes' margin.

## Rate limits and etiquette

- The live poller makes one request for all stocks per cycle, at most every 5 s (default 10 s), only during trading
  hours, and backs off up to 120 s on errors.
- Backfill waits at least 3 s between TWSE requests (TWSE blocks rapid calls).
- A backfill run makes 121 TWSE requests (99 `STOCK_DAY` for 9 listed stocks + 11 `MI_5MINS_HIST` + 11 `FMTQIK`; about 6 minutes with the 3 s pacing) and 11 FinMind requests for 6488 (FinMind allows 300 unauthenticated requests per hour); it runs on every ArgoCD sync (Sync hook). A failed backfill is not retried inside the Job; on the hub, at most 6 runs per automated sync of a revision (ArgoCD's retry; a manual sync starts another).
- FinMind allows a limited number of unauthenticated requests per hour; backfill only uses it for OTC stocks and
  failed months.
- Requests carry the User-Agent `tw-stock-demo/0.0.1 (educational demo)`.

## Terms

TWSE and TPEx open data are published for public use; MIS is an unofficial endpoint behind the TWSE website and may
change or block clients without notice; FinMind has its own terms and limits. This project uses them for a
non-commercial demonstration. Check each provider's current terms before any other use.
