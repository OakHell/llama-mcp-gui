.PHONY: test lint typecheck check

UV ?= uv run
PYTHON ?= python

test:
	$(UV) pytest -v --cov=llama_mcp_gui --cov-branch --cov-report=json --cov-report=term-missing
	$(UV) $(PYTHON) scripts/check_per_file_coverage.py --min-file 85 --min-total 90

lint:
	$(UV) ruff check .

typecheck:
	$(UV) mypy src

check: lint typecheck test
