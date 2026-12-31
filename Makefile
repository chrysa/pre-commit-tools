#!make
# makefile-tier: lib
ifneq (,)
	$(error This Makefile requires GNU Make)
endif

PYTHON      ?= python3
UV          ?= uv
RUN         ?= $(UV) run --locked --no-sync
PACKAGE_DIR  = pre_commit_hooks
PROJECT_NAME ?= pre-commit-tools

# ── Artifact isolation (host-run ruff/pytest/mypy) ──────────────────────────
# Keep tool caches OUT of the repo tree; run as the invoking host user.
UID ?= $(shell id -u)
GID ?= $(shell id -g)
_CACHE_BASE ?= $(if $(XDG_CACHE_HOME),$(XDG_CACHE_HOME),$(HOME)/.cache)/chrysa/$(PROJECT_NAME)
RUFF_CACHE_DIR ?= $(_CACHE_BASE)/ruff
MYPY_CACHE_DIR ?= $(_CACHE_BASE)/mypy
PYTHONPYCACHEPREFIX ?= $(_CACHE_BASE)/pycache
PYTEST_ADDOPTS ?= -p no:cacheprovider
export UID GID RUFF_CACHE_DIR MYPY_CACHE_DIR PYTHONPYCACHEPREFIX PYTEST_ADDOPTS

.DEFAULT_GOAL := help

.PHONY: $(shell grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | cut -d":" -f1 | tr "\n" " ")

help: ## Display this help message
	@echo "==================================================================="
	@echo "pre-commit-tools Development Environment"
	@echo "==================================================================="
	@echo ""
	@echo "Available commands:"
	@echo ""
	@for makefile in $(shell echo $(MAKEFILE_LIST) | sort); do \
		grep -E '^[a-zA-Z_-]+(\([^)]*\))?:.*?## .*$$' $$makefile 2>/dev/null | sort | \
			awk 'BEGIN {FS = ":.*?## "}; { \
				cmd = $$1; \
				desc = $$2; \
				if (match(cmd, /\([^)]+\)/)) { \
					args = substr(cmd, RSTART+1, RLENGTH-2); \
					gsub(/\([^)]+\)/, "", cmd); \
					printf "  \033[36m%-25s\033[0m \033[33m%-15s\033[0m %s\n", cmd, args, desc; \
				} else { \
					printf "  \033[36m%-25s\033[0m \033[33m%-15s\033[0m %s\n", cmd, "", desc; \
				} \
			}'; \
		echo ""; \
	done
	@echo "==================================================================="

# ── Installation ────────────────────────────────────────────────────────────

install: ## Install package with all extras
	$(UV) sync --locked --extra format_dockerfile --extra yaml

install-dev: ## Install package + dev dependencies (lint, type-check, test, build)
	$(UV) sync --locked --extra dev --extra pylint_report

install-pre-commit: ## Install and configure git pre-commit hooks
	$(UV) tool run pre-commit install
	$(UV) tool run pre-commit autoupdate

# ── Quality ──────────────────────────────────────────────────────────────────

lint: ## Run ruff linting
	$(RUN) ruff check $(PACKAGE_DIR)

format: ## Run ruff formatter
	$(RUN) ruff format $(PACKAGE_DIR)

format-check: ## Check ruff formatting (no changes)
	$(RUN) ruff format --check $(PACKAGE_DIR)

typecheck: ## Run mypy type checking
	$(RUN) mypy --config-file=pyproject.toml $(PACKAGE_DIR)

pylint: ## Run pylint static analysis
	pylint --rcfile=setup.cfg --reports=no --score=no --persistent=no $(PACKAGE_DIR)

quality: lint format-check typecheck ## Run lint + format-check + typecheck

pre-commit: ## Run all pre-commit hooks on every file
	pre-commit run --all-files --verbose

pre-commit-manual: ## Run manual-stage pre-commit hooks on every file
	pre-commit run --all-files --hook-stage manual

# ── Tests ────────────────────────────────────────────────────────────────────

test: ## Run test suite
	$(RUN) pytest

docker-test: ## Run test suite inside Docker (CI-compatible)
	docker build -f Dockerfile.test -t pre-commit-tools-test .
	@# coverage.xml is written out even when a test fails; its container paths become the checkout paths SonarCloud reads.
	docker run --rm -v "$(CURDIR)":/out pre-commit-tools-test \
		sh -c 'uv run --locked --no-sync pytest --cov=$(PACKAGE_DIR) --cov-branch --cov-report=xml:/tmp/coverage.xml --cov-report=term-missing; code=$$?; sed "s|<source>/app|<source>$(CURDIR)|" /tmp/coverage.xml > /out/coverage.xml; exit $$code'

test-cov: ## Run test suite with coverage report
	$(RUN) pytest --cov=$(PACKAGE_DIR) --cov-branch \
		--cov-report=xml:reports/coverage.xml \
		--cov-report=html:reports/coverage_html_report

test-fail-fast: ## Run tests and stop on first failure
	$(RUN) pytest --failed-first --showlocals -x

test-debug: ## Run tests and launch pdb on first failure
	$(RUN) pytest --failed-first --pdb

# ── Build & Release ──────────────────────────────────────────────────────────

clean: ## Remove all build / cache artefacts
	@rm -rf *.egg-info build/ dist/ reports/ .mypy_cache .coverage
	@find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true

build: clean ## Build source and wheel distribution packages
	$(UV) build

publish: build ## Upload distribution to PyPI
	$(UV) publish dist/*

publish-test: build ## Upload distribution to TestPyPI
	$(UV) publish --publish-url https://test.pypi.org/legacy/ dist/*

# ── Quality Gates ──────────────────────────────────────────────────────────────

quality-gate-baseline: ## Record baseline metrics for regression detection
	@$(RUN) python scripts/quality_gate.py baseline

quality-gate-verify: ## Verify no regression since baseline
	@$(RUN) python scripts/quality_gate.py verify

# ─── Compat aliases ───────────────────────────────────────────────────────────

dev: ## Start development environment (install package in editable mode)
	$(UV) sync --locked --extra dev

.PHONY: lock-check ci
lock-check: ## Check uv.lock is up to date with pyproject.toml
	$(UV) lock --check

ci: lock-check lint typecheck test  ## CI: run all checks (lint + typecheck + test)
