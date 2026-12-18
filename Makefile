PY ?= python

setup:            ## install with dev tools
	$(PY) -m pip install -e ".[dev]"
models:           ## optional semantic search models (~150 MB)
	$(PY) scripts/fetch_models.py
data:             ## regenerate the synthetic corpus (deterministic)
	$(PY) data/generate.py
seed:             ## build var/dev.sqlite
	chartwise seed dev
serve:            ## web app + MCP on http://127.0.0.1:8300
	chartwise serve
test:
	$(PY) -m pytest
lint:
	ruff check src tests eval scripts data/generate.py && ruff format --check src && mypy
eval:             ## held-out evaluation with the release gate
	$(PY) eval/run_all.py test --gate && $(PY) eval/run_all.py fresh --gate
eval-llm:         ## measure the free-model answer mode (needs OPENROUTER_API_KEY or a local server)
	$(PY) eval/qa.py fresh --llm

.PHONY: setup models data seed serve test lint eval eval-llm
