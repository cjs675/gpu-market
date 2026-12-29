.PHONY: dev check lint test

dev:
	uv run gpu-market --host 127.0.0.1 --port 8100

lint:
	uv run ruff check src tests

test:
	uv run pytest -q

check: lint test
