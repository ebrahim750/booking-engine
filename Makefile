.PHONY: help install test lint fmt seed serve clean

help: ## Show targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install: ## Create the venv and install with dev extras
	uv venv --python 3.12
	uv pip install -e ".[dev]"

test: ## Run the test suite
	python -m pytest

lint: ## Lint with ruff
	ruff check src tests

fmt: ## Format with ruff
	ruff format src tests

seed: ## Create the demo lodge
	python -m bookings --db bookings.db seed

serve: ## Run the API
	python -m bookings --db bookings.db serve

clean: ## Remove caches and the demo database
	rm -rf .pytest_cache .ruff_cache bookings.db
