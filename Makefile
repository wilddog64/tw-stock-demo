.PHONY: test lint
test:
	python3 -m pytest -q tests
lint:
	@if python3 -m pyflakes --version >/dev/null 2>&1; then python3 -m pyflakes stockdemo tests; else python3 -m py_compile stockdemo/*.py tests/*.py; fi
