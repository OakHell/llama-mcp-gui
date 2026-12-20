.PHONY: test lint typecheck check

UV ?= uv run
PYTHON ?= python

test:
	$(UV) pytest -v --cov=llama_mcp_gui --cov-branch --cov-report=json --cov-report=term-missing
	$(UV) pare-py check --fail-on-warn

lint:
	$(UV) ruff check .

typecheck:
	$(UV) mypy src

check: lint typecheck test
