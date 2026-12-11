# Operations

## Run locally

Export today's data (needs internet; writes four CSVs):

    python3 -m stockdemo.export daily --out out

Backfill the last N months (default 6). It is slow on purpose: at least 3 s between TWSE requests.

    python3 -m stockdemo.export backfill --out out --months 3

Load into any Postgres from the CSV directory (the loader reads the CSVs by relative path):

    cd out && psql -v ON_ERROR_STOP=1 -f ../sql/schema.sql -f ../sql/load.sql

Serve live metrics (port 8000). The poller makes no calls outside trading hours. Prices change only during weekday trading
hours 09:00–13:35 Taipei (17:00–21:35 Pacific, Sunday to Thursday, in winter); outside them the tiles keep the last
session's closing price.
For each snapshot, the poller uses top-level `z`, then nested `trade.z`, then the bid/ask midpoint, one side, or the last
known price.

    STOCKDEMO_POLL_SECONDS=10 python3 -m stockdemo.live
    curl -s localhost:8000/metrics | grep tw_stock

## Configuration

| Variable | Default | Used by |
|---|---|---|
| `STOCKDEMO_TICKERS` | `2330:tse,2317:tse,2454:tse,0050:tse,6488:otc,2308:tse,3711:tse,2303:tse,2881:tse,2412:tse` | exporter and poller; codes must be alphanumeric, market `tse` or `otc` |
| `STOCKDEMO_POLL_SECONDS` | `10` (minimum 5) | poller |

## Deploy on a cluster

Requirements: kube-prometheus-stack (for the ServiceMonitor and Grafana), a default StorageClass, and a Secret
`stock-demo-pg` with key `password` and optional key `grafana_password` in namespace `stock-demo`.

    kubectl kustomize .            # review what will be created
    kubectl apply -k .             # namespace, Postgres, CronJob, backfill Job, live poller

Both dashboard ConfigMaps are created by `kubectl apply -k .`; when Grafana’s sidecar watches all namespaces, no manual import is needed. To share the TAIEX-only view, open **加權指數 TAIEX — delayed data for demonstration** in Grafana and choose Share → Share externally. Confirm Grafana shows no warning, then copy the link. The dashboard has no template variable and its five panels query only `index_bar` rows with code `TAIEX`; anyone with the link can view delayed demonstration data. Grafana’s external share is stored in its database, so the hub Grafana deployment must use persistent storage for the link to survive pod restarts. A full hub rebuild removes that database; create a new share and send a new link afterward. Add a Grafana Postgres datasource with uid `tw-stock-pg` (host `stock-demo-pg.stock-demo:5432`, database `stockdemo`, user `grafana_ro`, password from Secret key `grafana_password`).

Upgrading from v0.0.3 with `kubectl apply -k`: the dashboard ConfigMap is renamed to `tw-stock-demo-dashboard-v2` and `apply` does not prune, so you **must** delete the old one: `kubectl -n stock-demo delete configmap tw-stock-demo-dashboard`. While both exist, Grafana refuses the duplicate title and stops updating every dashboard from that sidecar provider, not just this one. ArgoCD (prune) does this by itself.

On the hub cluster this is M2's job: an ArgoCD app pointing at the repo root, an ExternalSecret that syncs the password
from Vault, and the datasource and dashboard provisioned through the Grafana sidecars. Do not apply by hand there.

Run the SQL integration tests with `make test-sql`.

## Day-to-day

| Task | Command |
|---|---|
| Run the daily load now | `kubectl -n stock-demo create job --from=cronjob/stock-demo-daily daily-manual` |
| Re-run the backfill | `kubectl -n stock-demo delete job stock-demo-backfill --ignore-not-found && kubectl apply -k .` (Jobs cannot be restarted; on the hub, trigger an ArgoCD sync (`argocd app sync` or the UI); the hook re-creates the Job) |
| Check a load | `kubectl -n stock-demo logs job/<name> -c export` and `-c load` (on the hub the backfill Job exists only while it runs or after it failed; a succeeded run's logs go with it) |
| Row counts | `kubectl -n stock-demo exec stock-demo-pg-0 -- psql -U stockdemo -d stockdemo -c 'select count(*) from daily_bar'` |
| Live metrics | `kubectl -n stock-demo port-forward svc/stock-demo-live 8000` then `curl localhost:8000/metrics` |

For the Cloudflare link live check with a viewer, follow `docs/friend-session-runbook.md`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Daily Job failed, export exited 2 | `STOCK_DAY_ALL` unreachable or empty (holiday, TWSE maintenance). The Job makes one attempt (`backoffLimit: 0`); it is not retried until the next scheduled run, and that run fetches only its own day. On a holiday nothing is missing; otherwise re-run the Job by hand before the next trading day, or re-run the backfill later, to fill the missed day. |
| Backfill Job failed (sync failed) | The Job makes one attempt (`backoffLimit: 0`). Check the `export` and `load` container logs. On the hub, ArgoCD retries the sync up to 5 times, then stops for that revision. Fix the cause, then sync again; the daily run fills only the newest day, so history still needs a successful backfill. |
| Valuation or flows panel empty for a day | that source failed (stderr in the `export` log) or the stock is an ETF (no valuation upstream). |
| OTC valuation/flows missing for a day | The run came before TPEx published (stderr `not yet published`); re-run the daily Job by hand before the next trading day. |
| Valuation shows a red warning (`db has no time column`) | a Postgres target without `format: table`; fixed in v0.0.5 — every Postgres target declares it and `tests/test_assets.py` checks. |
| Live tiles empty | the poller restarted while the market was closed and Prometheus holds no sample from the last 3 days (long holiday) — values return at the next session's first poll; no usable bid or ask and no earlier price; or MIS blocking: `tw_stock_poll_errors_total` rising. |
| Live tiles do not change outside trading hours | expected: they show the last session's closing price while closed; `Market open` shows Closed. |
| Names show as codes | only backfill has run; the first daily run fills in names. |
| Postgres pod not starting | the Secret `stock-demo-pg` is missing, or the PVC cannot bind (no default StorageClass). |
