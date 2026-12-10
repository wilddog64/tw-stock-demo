# Changelog

- Add an Access-protected Cloudflare Tunnel connector for the demo host.

## v0.0.21 (unreleased)

- Serve demo-host Grafana over tailnet HTTPS (HTTP/2) with gzip; add deploy.sh browser-check.

- Fix the one-command install so deploy phases see the deployer kubeconfig.
- Load a pinned AppArmor profile for demo-host workloads so container processes can signal each other.

## v0.0.20 (unreleased)

- Add TPEx valuation and institutional flows for OTC stocks, with independent source failure and stale-data reporting.
- Run the daily Job at 12:30 UTC (20:30 Taipei), after the observed TPEx publication times.

## v0.0.19 (unreleased)

- The backfill Job is deleted once it succeeds, so the hub app no longer shows OutOfSync after every sync.

## v0.0.18 (unreleased)

- The 均線趨勢 tile is back to its v0.0.16 height (v0.0.17 stretched it into a large color block).

## v0.0.17 (unreleased)

- Valuation, 均線趨勢 (MA20) and 近10個交易日 work on a phone: dates as MM/DD, wrapped cells, and the two wide tables keep their first column in view. The KD row of the signal table is tall enough for its rates.

## v0.0.16 (unreleased)

- Panel 5 fits a phone with shorter rate text and wrapped columns; panel 3 SQL and tests are hardened from the v0.0.15 review.

## v0.0.15 (unreleased)

- Explain the TAIEX MA5 signal and split the two 整理 cases in the share dashboard.

## v0.0.14 (unreleased)

- Add six TAIEX signal readings with per-side historical hit rates and a market baseline to the share dashboard.

## v0.0.13 (unreleased)

- Volume in 張 and readable, data-fitted y-axes for volume and turnover bars.

## v0.0.12 (unreleased)

- Place the K-line period low label beside its arrow, away from the date labels.

## v0.0.11 (unreleased)

- K-line and volume/turnover panels use a trading-day category axis with period high/low markers; Business Charts is installed on hub Grafana by k3d-manager.

## v0.0.10 (unreleased)

- Added GitHub Actions CI to run `make test-all` on pull requests and pushes to `main` or version branches.
- Added a shareable TAIEX-only dashboard with MA5 signal and recent trading-day table; made PostgreSQL target data sources explicit for Grafana external sharing.

## v0.0.9 (unreleased)

- K-line moving averages draw as plain lines (no dot on every trading day).
- MA20 trend signal (均線趨勢): price above a rising MA20 = 偏多, below a falling MA20 = 偏空; a table for all stocks and TAIEX, and a tile for the selected stock.
- TAIEX parsers keep a month's good rows when TWSE sends one unreadable row or an empty data list; a month in which no row has a readable date is still reported in the backfill log.

## v0.0.8 (2026-12-02)

- TAIEX (加權指數) K-line in index points and market turnover in 億元 above the stock panels; the stock K-line title shows the selected code; 10 stocks by default (adds 2308, 3711, 2303, 2881, 2412).

## v0.0.7 (2026-12-01)

- Valuation headers read Code, Date, P/E, Dividend yield, P/B; dividend yield shown in %.

## v0.0.6 (2026-12-01)

- Daily Job makes one attempt; Valuation shows `code name` and plain dates; Last price and the K-line axis in NT$; flows panel says when its data starts; upgrade note: deleting the old dashboard ConfigMap is required.
- `make lint` requires pyflakes; `make test-all` runs every gate with promtool and Postgres required; MA20/MA60 tested on full windows.

## v0.0.5 (2026-12-01)

- Valuation panel renders (table query format); Taipei-time note; thousands separators on volume and institutional flows; each moving average starts once its window is full; unchanged price shows in a neutral colour; deeper backfill so the default 6-month view starts with full history (0.0.5b); the backfill Job no longer retries a failed pod, so a failure does not re-fetch the whole history inside the Job (0.0.5c).

## v0.0.4 (2026-12-01)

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

## v0.0.21 (unreleased)

- Add a one-command operator install, deploy, verification, drill and public-port probe wrapper for the demo host.
- Add a private, single-node k3s demo host overlay with pinned bootstrap, isolated collector namespace, deployer identity, and TAIEX-only Grafana.
- Record demo-host deploy refs, add workload rollback and guarded database backup/restore, and copy the k3s datastore before bootstrap reruns.
