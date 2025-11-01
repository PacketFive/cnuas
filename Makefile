PYTHON ?= python3

.PHONY: test test-control test-facility test-timing test-tools docs

test: test-control test-facility test-timing test-tools

test-control:
	cd cnuas && $(PYTHON) -m pytest -q

test-facility:
	cd facility && $(PYTHON) -m pytest -q

test-timing:
	cd timing && $(PYTHON) -m pytest -q

test-tools:
	cd tools && $(PYTHON) -m pytest -q

docs:
	$(PYTHON) -m mkdocs build --strict
