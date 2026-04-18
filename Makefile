.PHONY: test test-ir test-all fixtures-validate replay-check clean

PYTHON ?= python3
PYTEST = PYTHONPATH=src:. $(PYTHON) -m pytest

test:
	$(PYTEST) tests/ -q --tb=short

test-ir:
	$(PYTEST) tests/ir/ -v --tb=short

test-all:
	$(PYTEST) tests/ -q --tb=short

fixtures-validate:
	$(PYTHON) scripts/validate_fixtures.py

replay-check:
	$(PYTHON) scripts/replay_check.py

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name '*.pyc' -delete 2>/dev/null || true
	rm -rf .pytest_cache
