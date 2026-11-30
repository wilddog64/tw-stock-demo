# tw-stock-demo

A small Taiwan stock analysis demo for Grafana. Daily end-of-day OHLCV, valuation and institutional flows are stored in PostgreSQL; a separate live poller exposes delayed quotes as Prometheus metrics. The Kubernetes manifests (root `kustomization.yaml` plus `deploy/*.yaml`; render with `kubectl kustomize .`) are not applied in M1.

## Data sources and terms

Daily TWSE and TPEx data use their public open data endpoints. Live quotes use the unofficial TWSE MIS endpoint and may be delayed or unavailable. Backfill falls back to FinMind, which has low unauthenticated hourly limits. These sources are for demonstration; verify data before relying on it.

## Local run

Python 3.13+ and the standard library are sufficient for the app. Export CSVs with `python3 -m stockdemo.export daily --out out` or `python3 -m stockdemo.export backfill --out out --months 6`. Run the live metrics endpoint with `python3 -m stockdemo.live` (port 8000). Configure tickers with `STOCKDEMO_TICKERS` and the poll interval with `STOCKDEMO_POLL_SECONDS` (minimum 5 seconds).

Load generated CSVs by running `psql -v ON_ERROR_STOP=1 -f <repo>/sql/schema.sql -f <repo>/sql/load.sql` from the CSV output directory (`load.sql` reads `bars.csv` and the others by relative path); loading twice gives the same rows. Run offline checks with `make test`; run `make lint` for static checks.

## M2

M1 only packages manifests and a Grafana dashboard. M2 is expected to wire the app into the hub, provision the database password through Vault/External Secrets, and configure Grafana's Postgres datasource. No manifests are applied by M1.
