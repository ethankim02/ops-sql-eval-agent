PY ?= python

.PHONY: install build test lint reports eval-claude

install:
	$(PY) -m pip install -e '.[dev]'

build:
	$(PY) -m opssql build

test:
	$(PY) -m pytest -q

lint:
	ruff check src tests scripts && ruff format --check src tests scripts

# Everything that runs without an API key.
reports: build
	$(PY) -m opssql eval --generator gold
	$(PY) -m opssql taxonomy

# Calls the Claude API (needs credentials; about 40-80 requests).
eval-claude: build
	$(PY) -m opssql eval --generator claude --effort medium
