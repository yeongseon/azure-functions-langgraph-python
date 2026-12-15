VENV_DIR := .venv
PYTHON ?= python3
UV ?= uv
# Prefer the repository-local Hatch; keep the existing PATH-installed Hatch fallback and overrides.
LOCAL_HATCH := $(VENV_DIR)/bin/hatch
HATCH ?= $(shell if [ -f "$(LOCAL_HATCH)" ] && [ -x "$(LOCAL_HATCH)" ]; then \
	printf "%s" "$(LOCAL_HATCH)"; elif command -v hatch >/dev/null 2>&1; then \
	printf hatch; else printf "%s" "$(LOCAL_HATCH)"; fi)
HOST_PYTHON ?= $(HATCH) run python
LANES_PYTHON ?= $(HATCH) run table:python
AUDIT_PYTHON ?= $(HATCH) run python
AUDIT_ARGS ?=
CERTIFY_PYTHON ?= $(HATCH) run python

# Check an explicit tool path or a PATH command without accepting a directory as executable.
HATCH_READY = hatch_path=$$(command -v "$(HATCH)") && [ -f "$$hatch_path" ] && [ -x "$$hatch_path" ]
REQUIRE_UV = command -v "$(UV)" >/dev/null || { echo "uv is required to run bootstrap; install it from https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }

.PHONY: bootstrap
bootstrap:
	@test -d "$(VENV_DIR)" || { $(REQUIRE_UV); echo "Creating virtual environment..."; "$(UV)" venv --no-python-downloads --python "$(PYTHON)" "$(VENV_DIR)"; }
	@{ [ -f "$(LOCAL_HATCH)" ] && [ -x "$(LOCAL_HATCH)" ]; } || { $(REQUIRE_UV); echo "Installing Hatch..."; "$(UV)" pip install --quiet --python "$(VENV_DIR)/bin/python" hatch; }

.PHONY: ensure-hatch
ensure-hatch:
	@$(HATCH_READY) || { echo 'Hatch is required; run make install or supply an existing HATCH executable'; exit 1; }

# Only the setup command bootstraps. Routine quality/host targets remain read-only about setup.
.PHONY: prepare-hatch
prepare-hatch:
	@if ! { $(HATCH_READY); }; then \
		if [ "$(HATCH)" = "$(LOCAL_HATCH)" ]; then $(MAKE) bootstrap; \
		else echo 'The supplied HATCH executable is missing; correct HATCH or unset it' >&2; exit 1; fi; \
	fi

.PHONY: install
install: prepare-hatch
	@$(HATCH) env create
	@if [ -n "$$CI" ]; then \
		echo "CI detected: skipping pre-commit hook installation"; \
	else \
		$(MAKE) precommit-install; \
	fi

.PHONY: shell
shell: ensure-hatch
	@$(HATCH) shell

.PHONY: reset
reset: clean-all install
	@echo "Project reset complete."

.PHONY: hatch-clean
hatch-clean: ensure-hatch
	@$(HATCH) env remove || echo "No hatch environment to remove"

.PHONY: format
format: ensure-hatch
	@$(HATCH) run format

.PHONY: format-check
format-check: ensure-hatch
	@$(HATCH) run format-check

.PHONY: style
style: ensure-hatch
	@$(HATCH) run style

.PHONY: typecheck
typecheck: ensure-hatch
	@$(HATCH) run typecheck

.PHONY: lint
lint: ensure-hatch
	@$(HATCH) run lint

.PHONY: security
security: ensure-hatch security-inventory
	@$(HATCH) run security

.PHONY: check
check: ensure-hatch
	@$(MAKE) lint
	@$(MAKE) typecheck
	@echo "Lint and type check passed."

.PHONY: lint-workflows
lint-workflows: ensure-hatch
	@$(HATCH) run python tools/lint_release_workflows.py
	@$(HATCH) run python tools/lint_workflow_pins.py
	@$(HATCH) run python tools/lint_hatch_matrix.py

.PHONY: check-all
check-all: ensure-hatch
	@$(MAKE) lint-workflows
	@$(MAKE) check
	@$(MAKE) test
	@$(MAKE) security
	@echo "All checks passed including tests and security scan."

.PHONY: precommit
precommit: ensure-hatch
	@$(HATCH) run precommit

.PHONY: precommit-install
precommit-install: ensure-hatch
	@$(HATCH) run precommit-install

.PHONY: test
test: ensure-hatch
	@echo "Running tests..."
	@if [ -z "$${METADATA_DIST_DIR+x}" ]; then \
		echo "Built wheel/sdist metadata will be SKIPPED; run make build && make test-metadata for the full packaging check."; \
	fi
	@$(HATCH) run test

METADATA_PYTHON ?= $(HATCH) run python
DIST_DIR ?= dist
.PHONY: test-metadata
test-metadata:
	@METADATA_DIST_DIR="$(abspath $(DIST_DIR))" $(METADATA_PYTHON) -m pytest \
		-o addopts='' tests/test_python_version_metadata.py -v

.PHONY: certify-examples-published
certify-examples-published: ensure-hatch
	@$(CERTIFY_PYTHON) scripts/certify_primary_examples.py published $(CERTIFY_ARGS)

.PHONY: validate-official-examples
validate-official-examples: ensure-hatch
	@$(HATCH) run python -m tools.official_example_manifest

.PHONY: certify-examples-candidate
certify-examples-candidate: ensure-hatch
	@test -n "$(WHEEL)" || (echo "WHEEL=/path/to/candidate.whl is required" && exit 2)
	@$(CERTIFY_PYTHON) scripts/certify_primary_examples.py candidate --wheel "$(WHEEL)" $(CERTIFY_ARGS)

# Emulator lanes: each run starts its own Compose project (lg-<lane>-<shell pid>) with the emulator
# published on 127.0.0.1 only, and removes that project on success, failure or interrupt. A run
# never stops or removes a project it did not start. The INT/TERM/HUP trap is what makes /bin/sh
# (dash) run the EXIT trap on a signal; without it an interrupted run leaves the emulator up.
.PHONY: test-cosmos
test-cosmos: ensure-hatch
	@set -e; p="lg-cosmos-$$$$"; cert="$$(mktemp)"; \
	trap 'rm -f "$$cert"; docker compose -p "$$p" -f docker-compose.cosmos.yml down -v' EXIT; \
	trap 'exit 130' INT TERM HUP; \
	docker compose -p "$$p" -f docker-compose.cosmos.yml up -d --wait; \
	curl -fsk https://localhost:8081/_explorer/emulator.pem -o "$$cert"; \
	report="$$(mktemp)"; \
	trap 'rm -f "$$cert" "$$report"; docker compose -p "$$p" -f docker-compose.cosmos.yml down -v' EXIT; \
	COSMOS_EMULATOR_ENDPOINT=https://localhost:8081 COSMOS_REQUIRED=true \
	REQUESTS_CA_BUNDLE="$$cert" SSL_CERT_FILE="$$cert" $(HATCH) run cosmos:python -m pytest \
		-v --strict-markers -m integration tests/integration/test_cosmos_integration.py \
		--no-cov --junitxml="$$report"; \
	$(HATCH) run cosmos:python tools/check_junit.py "$$report" --area 'Cosmos integration=test_cosmos_integration'

.PHONY: test-table
test-table: ensure-hatch
	@set -e; p="lg-table-$$$$"; \
	trap 'docker compose -p "$$p" -f docker-compose.azurite.yml down -v' EXIT; \
	trap 'exit 130' INT TERM HUP; \
	docker compose -p "$$p" -f docker-compose.azurite.yml up -d --wait; \
	report="$$(mktemp)"; \
	trap 'rm -f "$$report"; docker compose -p "$$p" -f docker-compose.azurite.yml down -v' EXIT; \
	AZURITE_REQUIRED=true $(HATCH) run table:python -m pytest -v --strict-markers -m integration \
		tests/integration/test_table_store_integration.py tests/integration/test_checkpoint_conformance.py \
		tests/test_production_persistent_agent_example.py --no-cov --junitxml="$$report"; \
	$(HATCH) run table:python tools/check_junit.py "$$report" \
		--area 'Table integration=table_store_integration' \
		--area 'Blob conformance=checkpoint_conformance' \
		--area 'production persistent agent=production_persistent_agent'

.PHONY: test-openapi
test-openapi: ensure-hatch
	@$(HATCH) run openapi:test

.PHONY: cov
cov: ensure-hatch
	@$(HATCH) run cov
	@echo "Open htmlcov/index.html in your browser to view the coverage report."
	@echo "coverage.xml generated for Codecov upload."

# e2e lanes: a run whose inputs are unset fails instead of skipping (tests/e2e/conftest.py), so a
# missing deployment can never look like a pass. One local host serves only the native routes.
.PHONY: e2e-local
e2e-local: ensure-hatch
	@echo "Running the native-route e2e tests against a local host (E2E_BASE_URL=http://localhost:7071)..."
	@E2E_BASE_URL=http://localhost:7071 $(HATCH) run e2e-local

.PHONY: e2e-azure
e2e-azure: ensure-hatch
	@echo "Running all e2e tests against Azure (E2E_BASE_URL, E2E_BASE_URL_B and E2E_STREAM_BASE_URL must be set)..."
	@set -e; report="$$(mktemp)"; trap 'rm -f "$$report"' EXIT; \
	$(HATCH) run python -m pytest -v -m e2e tests/e2e/ --no-cov --tb=short --junitxml="$$report"; \
	$(HATCH) run python tools/check_junit.py "$$report" \
		--area 'native=test_langgraph_e2e' --area 'locks=test_langgraph_lock_e2e' \
		--area 'streaming=test_true_streaming_e2e'

.PHONY: host-smoke
host-smoke: ensure-hatch
	@$(HOST_PYTHON) tools/run_host_smoke.py

# The lanes import the Blob and Table SDKs, so they run in the table environment by default.
.PHONY: host-lanes
host-lanes: ensure-hatch
	@$(LANES_PYTHON) -m tools.run_host_lanes

.PHONY: audit-releases
audit-releases:
	@$(AUDIT_PYTHON) -m tools.audit_releases $(AUDIT_ARGS)

.PHONY: build
build: ensure-hatch
	@$(HATCH) build

.PHONY: publish-test
publish-test: ensure-hatch
	@$(HATCH) publish --repo test

.PHONY: version
version: ensure-hatch
	@echo "Current version:"
	@$(HATCH) version

.PHONY: docs
docs:
	@if [ -n "$$CI" ]; then \
		echo "CI detected: running MkDocs directly"; \
		python -m pip install --upgrade pip > /dev/null 2>&1 || true; \
		pip install "mkdocs<2.0" "mkdocs-material<10.0" "mkdocstrings[python]<1.0" > /dev/null 2>&1; \
		mkdocs build; \
	else \
		$(MAKE) ensure-hatch > /dev/null; \
		$(HATCH) run mkdocs build; \
	fi

.PHONY: docs-serve
docs-serve: ensure-hatch
	@$(HATCH) run docs

.PHONY: doctor
doctor:
	@echo 'check/test require Hatch, Python 3.11+, ruff, mypy, pytest, pytest-cov and project dependencies.'
	@echo 'test-table/test-cosmos require Docker Compose and free loopback ports; test-cosmos also needs curl and the cosmos extra.'
	@echo 'host-smoke requires func, azurite and the dev extra; e2e-azure requires deployed E2E_BASE_URL, E2E_BASE_URL_B and E2E_STREAM_BASE_URL.'
	@echo 'host-lanes requires func, azurite and the table environment (dev, azure-table and azure-blob extras).'
	@$(HATCH_READY) || { echo 'Missing Hatch: run make install'; exit 1; }
	@env_path="$$($(HATCH) env find)"; \
	test -x "$$env_path/bin/python" || { echo 'Missing Hatch environment: run make install'; exit 1; }; \
	"$$env_path/bin/python" -c 'import sys, ruff, mypy, pytest, pytest_cov, azure_functions_langgraph; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'

.PHONY: clean
clean:
	@rm -rf *.egg-info dist build __pycache__ .pytest_cache

.PHONY: clean-all
clean-all: clean
	@find . -type d -name "__pycache__" -exec rm -rf {} +
	@find . -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete
	@rm -rf .mypy_cache .ruff_cache .pytest_cache .coverage coverage.xml htmlcov .DS_Store $(VENV_DIR) site

.PHONY: help
help:
	@echo "Available commands:" && \
	grep -E '^\.PHONY: ' Makefile | cut -d ':' -f2 | xargs -n1 echo "  - make"

SECURITY_PYTHON ?= $(HATCH) run python
SECURITY_OUTPUT ?= security-results
PROFILE ?= base
SCAN_OUTCOME ?= unknown
.PHONY: security-inventory security-bandit-evidence security-semgrep-evidence security-audit-policy security-runtime-audit security-runtime-report
security-inventory security-bandit-evidence:
	@$(SECURITY_PYTHON) -m tools.security_evidence bandit --output "$(SECURITY_OUTPUT)/bandit"
security-semgrep-evidence:
	@$(SECURITY_PYTHON) -m tools.security_evidence semgrep --outcome "$(SCAN_OUTCOME)" --output "$(SECURITY_OUTPUT)/semgrep"; code=$$?; test $$code -eq 0 -o $$code -eq 3
security-audit-policy:
	@$(SECURITY_PYTHON) scripts/check_audit_exceptions.py .github/pip-audit-ignore.txt
security-runtime-audit:
	@test -n "$(WHEEL)" && test -f "$(WHEEL)" || { echo "WHEEL must name one existing candidate wheel"; exit 2; }
	@$(SECURITY_PYTHON) -m tools.audit_candidate --wheel "$(WHEEL)" --profile "$(PROFILE)" --output "$(SECURITY_OUTPUT)/runtime-audit"
security-runtime-report:
	@$(SECURITY_PYTHON) -m tools.runtime_audit "$(REPORT)" --exit-status "$(AUDIT_EXIT)" --output "$(SECURITY_OUTPUT)/runtime-audit"

.PHONY: example-sse-client-check example-sse-client
example-sse-client-check:
	$(PYTHON) -m unittest discover -s examples/true_streaming_agent -p test_client.py -v

example-sse-client:
	$(PYTHON) examples/true_streaming_agent/client.py $(CLIENT_ARGS)
