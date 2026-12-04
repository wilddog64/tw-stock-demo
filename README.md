# tw-stock-demo

A small Taiwan stock analysis demo for Grafana. It is built to run on a Kubernetes cluster that already has Grafana and
Prometheus (kube-prometheus-stack).

- **Dashboards:** K-line and volume use a trading-day axis (Business Charts plugin, installed on the hub Grafana by k3d-manager); the main stock dashboard includes TAIEX K-line in index points and market turnover in 億元; a TAIEX-only dashboard adds a faster MA5 trend signal and six signals with past hit rates for external sharing.
- **Daily data:** end-of-day prices (OHLCV), valuation (P/E, dividend yield, P/B) and institutional net flows from TWSE
  and TPEx open data, loaded into PostgreSQL by a CronJob after both exchanges publish.
- **Live quotes:** a poller reads delayed quotes from the TWSE MIS endpoint during Taipei trading hours and serves them
  as Prometheus metrics.
- **Dashboard:** K-line with red-up / green-down candles and MA5/MA10/MA20/MA60, a volume pane, a low-point marker,
  institutional flows, valuation and live price tiles, plus an MA20 trend signal (均線趨勢) table and tile, switchable by stock code.

Data is delayed and for demonstration only. It is not investment advice.

## Quick start (local, no cluster)

Python 3.13+ and the standard library are all the app needs.

    make test                                   # offline tests against captured responses
    python3 -m stockdemo.export daily --out out # today's CSVs from the live sources
    python3 -m stockdemo.live                   # live metrics on http://localhost:8000/metrics

Pick stocks with `STOCKDEMO_TICKERS` (default `2330:tse,2317:tse,2454:tse,0050:tse,6488:otc,2308:tse,3711:tse,2303:tse,2881:tse,2412:tse`; `tse` = TWSE listed,
`otc` = TPEx).

## CI

Every pull request and every push to `main` or a `v*` branch runs `make test-all`: lint, pytest with promtool required,
and the SQL tests in PostgreSQL. Run the same gate locally with `make test-all`.

## Documentation

| Doc | What it covers |
|---|---|
| [Architecture](docs/architecture.md) | components, data flow, schedules, Kubernetes objects |
| [Data sources](docs/data-sources.md) | each endpoint, its format quirks, rate limits and terms |
| [Data model](docs/data-model.md) | Postgres tables, CSV files, Prometheus metrics, dashboard panels |
| [Operations](docs/operations.md) | running locally, deploying, backfilling, troubleshooting |
| [Development](docs/development.md) | tests, fixtures, rules for changes, release process |
| [Future: broker API integration](docs/future-broker-integration.md) | not planned: the questions, stages and guardrails if this ever trades a real account |
| [Changelog](CHANGELOG.md) | what each version added |

## Status

| Milestone | State |
|---|---|
| v0.0.3: live price between trades | done |
| M1 (v0.0.1): loader, live poller, schema, manifests, dashboard, offline tests | done |
| M2: deploy on the hub cluster (ArgoCD app, database password from Vault via External Secrets, Grafana Postgres datasource) | planned |
