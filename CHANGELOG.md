# Changelog

## v0.0.4 (unreleased)

- Taiwan K-line colors, MA10, volume pane, low marker, Chinese names in the picker, fixed uid, live tiles readable on any range.

## v0.0.3 (2026-11-30)

- Keep live prices available between trades using the nested last trade (`trade.z`), bid/ask midpoint, one-sided quote,
  or last known price.

## v0.0.2 (2026-11-30)

- Hub readiness: least-privilege Grafana reader, sidecar dashboard ConfigMap, ArgoCD sync ordering and backfill hook.
- Review fixes: bounded backfill hook (one retry, 30 minutes) and Postgres TCP readiness probe.

- Documentation: README, architecture, data sources, data model, operations, development.

## v0.0.1 (2026-11-30)

- Exporter (`stockdemo.export daily|backfill`) for TWSE `STOCK_DAY_ALL`, `BWIBBU_ALL`, `T86`, `STOCK_DAY`, TPEx daily
  close and the FinMind fallback, writing four CSVs.
- Postgres schema and idempotent loader (`sql/schema.sql`, `sql/load.sql`).
- Live poller (`stockdemo.live`) with Prometheus metrics, Taipei trading-hours gate and backoff.
- Kubernetes manifests (root `kustomization.yaml`, `deploy/`) and the Grafana dashboard.
- Offline tests against responses captured on 2026-11-30.
- Review fixes: backfill output now loads, foreign net includes foreign dealers, TPEx trade counts, real company names
  kept across backfills, input hardening, `PGDATA` subdirectory.
