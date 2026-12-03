# Development

## Tests

    make test     # python3 -m pytest -q tests
    make lint     # pyflakes (required; fails if not installed)
    make test-all # lint, tests with REQUIRE_PROMTOOL=1, then make test-sql (docker)

CI runs `make test-all` on every pull request and every push to `main` or a `v*` branch.

The tests never use the network: `tests/conftest.py` replaces `urllib.request.urlopen` with a function that fails, and
every test that needs data loads a captured response from `tests/fixtures/`.

| File | Covers |
|---|---|
| `tests/test_parse.py` | each source's parser: ROC dates, numbers, dropped no-trade bars, T86 columns, MIS trade/last-trade/mid/one-side prices |
| `tests/test_export.py` | the four CSVs and headers, degraded sources, exit codes, backfill throttle and FinMind fallback, the backfill Job's 11-month argument and consecutive months |
| `tests/test_live.py` | trading-hours gate, backoff, `/metrics` text, label escaping, minimum interval |
| `tests/test_echarts_scripts.py` | category-axis options, candle and marker data, formatting, empty frames, and script safety (Node required by `make test-all`) |
| `tests/test_assets.py` | manifests render and follow the rules below; the ConfigMap matches the source files; dashboard structure (colors, panels, live-tile queries, layout) and datasources |
| `tests/test_sql.py` | load twice gives the same rows; backfill keeps real names; also runs the dashboard SQL (`make test-sql`; skips unless `psql`, `pg_ctl` and `initdb` are installed); MA windows checked on 65 rows |
| `tests/test_promql.py` | evaluates live-tile expressions with `promtool` (skipped when `promtool` is not installed); `REQUIRE_PROMTOOL=1` makes a missing promtool a failure |

To run `test_sql.py` without installing Postgres, use the pinned image:

    docker run --rm -v "$PWD":/src:ro postgres:17-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73 \
      sh -c 'apk add --no-cache python3 py3-pytest py3-yaml >/dev/null && cp -r /src /work && chown -R postgres /work && cd /work && su postgres -c "REQUIRE_PSQL=1 python3 -m pytest -q -rs tests/test_sql.py"'

## Fixtures

`tests/fixtures/` holds real responses captured on 2026-11-30 (endpoints in `tests/fixtures/README.md`). Treat them as
read-only. If a source changes format, capture a new response, keep the old file for comparison, and say so in the
fixture README.

## Rules for changes

- Standard library only in the app (no requests, pandas, psycopg …).
- No network in tests.
- Prices are `Decimal`, never float. Never store a bar with a missing price. Live prices follow top-level trade → nested last trade (`trade.z`) → mid → one side → kept; `pz` itself stays unused.
- Never call MIS outside trading hours or more often than every 5 s; keep at least 3 s between TWSE backfill calls.
- Manifests: everything in `stock-demo`, images pinned by digest, non-root with limits, no Secret objects, no
  ClusterRole, no ServiceAccount token mount. The code lives once, in `stockdemo/` and `sql/`; the root
  `kustomization.yaml` reads it directly (never copy it under `deploy/`).
- No passwords or tokens in the repo.

## Process

Work is planned and reviewed from the k3d-manager repo, where specs live under `docs/plans/` and bugs under
`docs/tw-stock-demo/bugs/`. Each milestone is a version branch (`v0.0.1`, `v0.0.2`, …) merged into `main` by pull
request. A pull request needs a blind Argon review before it can merge (required status `review/argon`).
