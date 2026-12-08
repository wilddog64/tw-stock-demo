# Architecture

## Components

```
                 TWSE / TPEx open data           TWSE MIS (delayed quotes)
                          │                                 │
              (weekdays 12:30 UTC)                (every 10 s, Taipei trading hours)
                          ▼                                 ▼
 ┌────────────── CronJob stock-demo-daily ─────┐   ┌── Deployment stock-demo-live ──┐
 │ init: python -m stockdemo.export daily      │   │ python -m stockdemo.live        │
 │        → CSVs in an emptyDir (/work)        │   │ GET /metrics, GET /healthz :8000│
 │ main: psql -f schema.sql -f load.sql        │   └───────────────┬─────────────────┘
 └──────────────────────┬──────────────────────┘                   │ ServiceMonitor (30 s)
                        ▼                                          ▼
          StatefulSet stock-demo-pg (Postgres 17)            Prometheus
                        │                                          │
                        └──────────────► Grafana ◄─────────────────┘
                              datasource uid tw-stock-pg   datasource uid prometheus
```

| Part | Code | Runs as |
|---|---|---|
| Parsers | `stockdemo/parse.py` | library: raw JSON → normalized rows (no network) |
| HTTP | `stockdemo/fetch.py` | `urllib` GET, 20 s timeout, one retry, demo User-Agent |
| Exporter | `stockdemo/export.py` | `daily` (CronJob) and `backfill` (one-off Job) → CSV files |
| Loader | `sql/schema.sql`, `sql/roles.sql`, `sql/load.sql` | `psql` from the CSV directory; idempotent upserts |
| Live poller | `stockdemo/live.py` | Deployment; Prometheus text on port 8000 |
| Config | `stockdemo/config.py` | `STOCKDEMO_TICKERS` |
| Dashboard | `dashboards/tw-stock-demo.json` | Grafana 12 JSON, generated as sidecar-labeled ConfigMap `tw-stock-demo-dashboard-v2` |

The app has no third-party Python dependencies. It needs no custom image: the code ships as a ConfigMap
(`configMapGenerator` in the root `kustomization.yaml`), mounted at `/app` (Python files under `/app/stockdemo/`, SQL files at `/app/*.sql`) with `PYTHONPATH=/app`, into the
pinned `python:3.13-slim` image. The loader uses the pinned `postgres:17-alpine` image's `psql`.

## Data flow

1. **Daily (CronJob `stock-demo-daily`, `30 12 * * 1-5` UTC = 20:30 Taipei):** the exporter reads `STOCK_DAY_ALL` for
   prices and the latest trade date, then `BWIBBU_ALL` (valuation) and `T86` (institutional flows) for that date, plus `MI_5MINS_HIST` and `FMTQIK` for the latest trade month (also the previous month during days 1–7), and the
   TPEx daily close, `tpex_mainboard_peratio_analysis` valuation and `tpex_3insti_daily_trading` flows for `otc` stocks. It writes `bars.csv`, `valuation.csv`, `flows.csv`, `tickers.csv` and `index.csv`. Then `psql`
   creates the tables if needed and upserts each CSV through a temporary staging table.
2. **Backfill (Job `stock-demo-backfill`, an ArgoCD Sync hook that runs on every sync):** month by month for the last 11 months (the Job passes `--months 11`; the CLI default is 6), so the default 6-month view starts with at least 59 earlier bars for MA60. TWSE
   `STOCK_DAY` per listed stock and `MI_5MINS_HIST` plus `FMTQIK` per month, at least 3 s apart; OTC stocks and failed months fall back to FinMind. It writes
   prices only (the other CSVs are header-only so the same loader runs). ArgoCD deletes the Job once it succeeds; a failed Job
   stays until the next sync.
3. **Live:** one MIS request per cycle for all stocks, only Mon–Fri 09:00–13:35 Asia/Taipei. Outside those hours the
   poller makes no calls and keeps serving the last values.

## Failure behaviour

| Failure | Result |
|---|---|
| `STOCK_DAY_ALL` fails | `export daily` exits 2; the Job fails after one attempt (`backoffLimit: 0`) and nothing is loaded; the daily run fetches only the newest trading day, so the missed day stays empty unless the Job is re-run by hand before the next trading day or the backfill runs again |
| The backfill Job fails (load error, or no rows fetched) | The Job makes one attempt (`backoffLimit: 0`), so the fetch is not repeated inside the Job; the Sync hook fails the sync. On the hub, ArgoCD's automated sync retries up to 5 times per revision (k3d-manager ApplicationSet); with `kubectl apply -k` there is no retry |
| `BWIBBU_ALL` or `T86` fails | that source contributes no rows; other sources still load (message on stderr) |
| A TPEx source fails or has older data | other sources still load; the failure or stale date is reported on stderr, and older rows keep their own date |
| A TWSE backfill month fails | that month comes from FinMind instead |
| An MIS poll fails | `tw_stock_poll_errors_total` goes up, old values stay, the interval doubles up to 120 s, reset on success |
| A quote has no top-level trade (`z` is `-`) | report nested last trade (`trade.z`), else bid/ask midpoint, else the one available side, else keep the last price |

## Kubernetes objects

Everything is in namespace `stock-demo` (render with `kubectl kustomize .`):

| Object | Name | Notes |
|---|---|---|
| Namespace | `stock-demo` | |
| StatefulSet + Service | `stock-demo-pg` | Postgres 17, 1 replica, 2 Gi PVC, uid 70, `fsGroup: 70`, `PGDATA` in a subdirectory |
| CronJob | `stock-demo-daily` | `concurrencyPolicy: Forbid`, `timeZone: Etc/UTC` |
| Job | `stock-demo-backfill` | same shape as the CronJob's pod |
| Deployment + Service | `stock-demo-live` | port `metrics` 8000 |
| ServiceMonitor | `stock-demo-live` | label `release: kube-prometheus-stack`, every 30 s |
| ConfigMap | `stock-demo-app-<hash>` | generated from `stockdemo/*.py` and `sql/*.sql` |

Every container runs non-root with `allowPrivilegeEscalation: false`, requests and limits. No pod mounts a
ServiceAccount token. There is no ClusterRole. The database password comes from Secret `stock-demo-pg` (key
`password` and optional `grafana_password`), which this repo does not create: M2 adds an ExternalSecret that
syncs it from Vault.

## ArgoCD ordering

Postgres Service and StatefulSet use sync wave 0; the daily CronJob, backfill Sync hook, and live poller resources use wave 1. The backfill hook is deleted once it succeeds, and a failed one is deleted before recreation on the next sync, so immutable pod templates follow app ConfigMap changes. Postgres readiness checks `pg_isready` before wave 0 is healthy.
