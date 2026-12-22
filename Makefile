# Python 3.10-3.13 (pyarrow publishes wheels for these): the newest one on PATH, else python3.
# Override with: make setup PYTHON=/path/to/python3.12
PYTHON ?= $(firstword $(foreach v,3.13 3.12 3.11 3.10,$(shell command -v python$(v) 2>/dev/null)) python3)
VENV := .venv
RUN := $(VENV)/bin/python

.PHONY: setup test test-offline install demo cleanup

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --require-hashes -r requirements-dev.txt

# Only the tests that need no B2 credentials, even when B2_* is set (.env or environment).
test-offline:
	$(RUN) -m pytest -m "not b2"

# Offline tests, plus the tests against B2 when B2_* settings are present (.env or environment).
test:
	$(RUN) -m pytest

# Installs the b2-mcap-archive command from this checkout (needs uv).
install:
	uv tool install --editable .

# make demo PREFIX="$$B2_SAMPLE_ROOT" runs under that prefix; without PREFIX, under a fresh one.
demo:
	$(RUN) -m mcap_b2_archive $(if $(PREFIX),--prefix "$(PREFIX)") demo

# Deletes the objects of a demo kept with `demo --keep --manifest FILE`.
cleanup:
	@test -n "$(MANIFEST)" || { echo "usage: make cleanup MANIFEST=<manifest file>"; exit 2; }
	$(RUN) -m mcap_b2_archive cleanup --manifest $(MANIFEST)
