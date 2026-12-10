.PHONY: test lint test-all test-sql demo-host-install
test:
	python3 -m pytest -q tests
lint:
	@if python3 -m pyflakes --version >/dev/null 2>&1; then python3 -m pyflakes stockdemo tests; else echo 'make lint: pyflakes is not installed (python3 -m pip install pyflakes==3.2.0)' >&2; exit 1; fi

test-all:
	$(MAKE) lint
	REQUIRE_PROMTOOL=1 REQUIRE_NODE=1 REQUIRE_SHELLCHECK=1 python3 -m pytest -q -rs tests
	$(MAKE) test-sql

test-sql:
	docker run --rm -v "$(CURDIR)":/src:ro postgres:17-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73 \
	  sh -c 'apk add --no-cache python3 py3-pytest py3-yaml >/dev/null && cp -r /src /work && chown -R postgres /work && cd /work && su postgres -c "REQUIRE_PSQL=1 python3 -m pytest -q -rs tests/test_sql.py"'

demo-host-install:
	@if [ -z "$(HOST)" ] || [ -z "$(REF)" ]; then echo 'usage: make demo-host-install HOST=<ssh-host> REF=<40-hex-ref> [ARGS="--skip-install --drills"]' >&2; exit 2; fi
	@HOST="$(HOST)" REF="$(REF)" ARGS="$(ARGS)" bash -c 'exec bash deploy/demo-host/install-remote.sh "$$HOST" "$$REF" $$ARGS'
