# Python 3.10-3.13 (pyarrow publishes wheels for these). Override with: make setup PYTHON=python3.13
PYTHON ?= python3
VENV := .venv
RUN := $(VENV)/bin/python

.PHONY: setup test demo cleanup

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --require-hashes -r requirements-dev.txt

# Offline tests always run; tests against B2 run when B2_* settings are present (.env or environment).
test:
	$(RUN) -m pytest

demo:
	$(RUN) -m mcap_b2_archive demo

# Deletes the objects of a demo kept with `demo --keep --manifest FILE`.
cleanup:
	@test -n "$(MANIFEST)" || { echo "usage: make cleanup MANIFEST=<manifest file>"; exit 2; }
	$(RUN) -m mcap_b2_archive cleanup --manifest $(MANIFEST)
