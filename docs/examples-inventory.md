# Examples Inventory and Decision Record

This document records a directory inventory, known references, verification coverage, and proposed lifecycle decisions for every directory in `examples/`, reviewed against main on 2026-12-04. It is partial work for issue #1122: no example is deleted, moved, or approved for retirement here. Reference lists highlight known dependencies rather than an exhaustive external-link census.

For upstream replacement candidates, do not delete or retire custom examples until equivalent official replacements pass verification on installed wheels and live Azure hosts. Relocating utility scripts or proof fixtures instead requires preserved behavior, assertions, imports and public-path references, not an unrelated upstream Azure run. Premature removal risks breaking adapter coverage, regression fixtures, or contributor reservations.

## Contributor Reservations and Disjoint Scope

Work on examples must respect contributor-reserved issues and active pull requests:

- **Issue #818**: Reserved for outside contributors. Covers an offline example for streaming disconnects and cancellation. An outside contributor has requested assignment to build an offline streaming walkthrough (claim pending maintainer response). No maintainer automation or consolidation task may claim, overlap, or duplicate this work.
- **Issue #819 and PR #828**: Reserved for outside contributors. PR #828 adds a newcomer-friendly examples guide in `docs/examples/index.md`, a Makefile check target (`make docs-examples-check`), navigation entry in `mkdocs.yml`, and link checker in `tools/check_example_navigation.py`. PR #828's checker requires every `examples/*/README.md` in the repository to appear in the guide. Running that check against the current repository fails with eight unlisted examples (`e2e_durable_app`, `e2e_topology_app`, `existing_function_app`, `official_langgraph_conversation`, `platform_thread_isolation`, `run_observer_offline_proof`, `service_bus_sessions`, `streaming_authorization`) because PR #828 currently lists only 25 examples. This dependency must be coordinated with the contributor on #819 / #828 before merging. This maintainer inventory stays disjoint from PR #828. It lives in `docs/examples-inventory.md` without editing `mkdocs.yml` or `examples/README.md`, and prevents premature deletions that would break PR #828's link validation.
- **Merged PR #1144**: Added the [upstream compatibility matrix](upstream-compatibility.md), which is authoritative for the seven selected scenarios and their evidence limits. Calculator tests substitute a fake model; original Postgres/provider conversation parity is blocked. Functional tasks and interrupt/resume have registered-handler evidence, streaming updates have local-host evidence, and none establishes a new Azure replacement run.
- **Merged PR #1141**: Added standalone parallel-Send parity tests. Shared aggregate-certifier integration remains separate; no Core Tools or Azure execution is claimed.
- **Merged PRs #1136, #1139 and #1142**: Installed-wheel parity gates, tutorial cleanup and Python 3.15 probe documentation are current repository state, not active reservations. Contributor claims below are a dated snapshot and must be rechecked before any later move or deletion.

## Decisions Summary

The inventory classifies each directory under one of five decisions:

- **keep**: Retain for its current distinct purpose; this is not permanent approval or a stability promotion.
- **candidate-replace-by-upstream**: Candidate for replacement once an official upstream scenario is verified on installed wheels and live hosts.
- **merge**: Utility or tool candidate for consolidation into repository root scripts or tools.
- **move-to-tests**: Verification harness candidate for migration into test fixtures.
- **remove**: Confirmed redundant example ready for deletion (none proposed here; the current evidence does not meet the replacement conditions below).

| Directory | Decision | Primary Role | Verification Coverage |
| --- | --- | --- | --- |
| `async_agent` | candidate-replace-by-upstream | Async coroutine execution | Smoke test |
| `azure_openai_agent` | keep | Azure OpenAI integration | Primary certification, unit |
| `conversation_memory` | candidate-replace-by-upstream | Multi-turn thread state | Primary certification, unit |
| `cosmos_checkpoint_azure` | keep | Cosmos DB persistence | Startup test, smoke test |
| `durable_async_agent` | keep | Durable Functions orchestration | Smoke test |
| `e2e_app` | keep | Real-Azure release gate | GitHub Actions release gate |
| `e2e_durable_app` | keep | Durable cloud test fixture | Unit tests, dispatch-only e2e workflow |
| `e2e_topology_app` | keep | Network topology verification | Unit tests, opt-in cloud smoke |
| `existing_function_app` | keep | Existing app blueprint | Unit and policy tests |
| `local_curl` | merge | Local shell curl scripts | Smoke test |
| `maintenance_timer` | keep | Stale thread lock reset timer | Settings and startup tests |
| `managed_identity_storage` | keep | Entra ID keyless storage | Startup and doc tests |
| `observability_app_insights` | keep | Application Insights telemetry | Transcript and smoke tests |
| `official_langgraph_basic` | keep | Upstream basic StateGraph | Primary certification, wheel, manual Azure |
| `official_langgraph_conversation` | keep | Upstream conversation baseline | Primary certification, wheel, manual Azure |
| `openapi_bridge` | keep | OpenAPI metadata forwarding | Interop and smoke tests |
| `persistent_agent_blob_table` | keep | Blob and Table persistence | Startup and smoke tests |
| `platform_compat_sdk` | keep | LangGraph Platform SDK API | SDK client tests, smoke test |
| `platform_thread_isolation` | keep | Sequential per-thread state separation | Thread isolation test, smoke test |
| `postgres_checkpoint_production` | keep | PostgreSQL persistence | Settings and troubleshooting tests |
| `production_auth` | keep | Per-graph host authorization levels | Smoke test |
| `production_persistent_agent` | keep | Flagship production blueprint | Primary certification, table CI, unit, manual Azure |
| `run_observer` | keep | RunObserver hook lifecycle | OTel and smoke tests |
| `run_observer_offline_proof` | move-to-tests | Telemetry payload redaction proof | Offline proof mutation tests |
| `run_observer_otel` | keep | OpenTelemetry span export | Smoke and observer tests |
| `service_bus_agent` | keep | Queue-triggered agent | Startup and smoke tests |
| `service_bus_sessions` | keep | Session-to-thread queue routing | Session and topology tests |
| `simple_agent` | keep | Minimal HTTP Quickstart | Walkthrough and doc tests |
| `sqlite_checkpoint_local` | keep | Local SQLite checkpointer | Walkthrough and demo tests |
| `streaming_authorization` | keep | Streaming authorization checks | Contract and lifetime tests |
| `tool_calling_agent` | candidate-replace-by-upstream | Tool loop with Azure OpenAI | Primary certification, unit |
| `true_streaming_agent` | keep | True HTTP chunked streaming | GitHub Actions e2e, unit |
| `versioned_output_agent` | candidate-replace-by-upstream | v1 versus v2 output formats | Shape comparison tests |

---

## Detailed Directory Inventory

### Shared CI and Release Coverage

The baseline CI workflow (`.github/workflows/ci-test.yml`) exercises example tests. The release `wheel-tests` job (`.github/workflows/publish.yml`) runs the suite against the installed wheel; it does not install or host every example application. Example-specific clean-install and host checks are limited to the lanes listed below. “Primary certification” in the summary means published/candidate clean-install checks, not Azure certification. Historical Azure observations do not certify the current candidate.

### async_agent

- **Directory**: `examples/async_agent`
- **Unique Learning Purpose**: Teaches the native asynchronous execution path. Shows coroutine nodes (`async def`), `async_mode=True` registration, awaiting `ainvoke` and `astream`, and offloading the per-thread lock to a background thread with `asyncio.to_thread` so the worker event loop stays unblocked.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/async_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://langchain-ai.github.io/langgraph/how-tos/async/`
- **Verification Tier**: Smoke test only (`tests/test_examples_smoke.py`). It exercises imports and basic graph compilation. It has no live Azure deployment or installed-wheel host certification.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: candidate-replace-by-upstream.
- **Reason**: The official LangGraph catalog includes async and functional patterns. Once an official async scenario runs against the adapter on installed wheels, a custom async example becomes redundant.
- **Evidence Required Before Deletion**:
  - An official upstream async case (such as functional-task or an upstream async StateGraph) verified on installed wheels and validated on a live Azure host, matching the repository governing rule.
  - Assertions preserved: coroutine node dispatch via `ainvoke`/`astream`, per-thread lock offloading via worker thread, and buffered SSE chunk delivery with proper frame formatting.
  - References updated in `mkdocs.yml` and `examples/README.md`, keeping PR #828's example navigation intact.

### azure_openai_agent

- **Directory**: `examples/azure_openai_agent`
- **Unique Learning Purpose**: Teaches connecting a LangGraph agent to a live Azure OpenAI chat deployment. Demonstrates credential handling, deployment name configuration, and the deterministic fake model fallback (`AGENT_MODEL_MODE=fake`) for testing without cloud credentials.
- **References**:
  - Tests: `tests/test_azure_openai_deploy_docs.py`, `tests/test_example_install_certification.py`, `tests/test_example_model_modes.py`, `tests/test_examples_smoke.py`
  - Docs: `docs/adapter-reference.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `README.ja.md`, `README.ko.md`, `README.zh-CN.md`, `examples/README.md`, `examples/azure_openai_agent/README.md`, `examples/conversation_memory/README.md`, `examples/production_persistent_agent/README.md`, `examples/tool_calling_agent/README.md`
  - Scripts and Tools: `scripts/certify_primary_examples.py`
  - CI Workflows: Run in primary example certification lanes
  - Makefile: `Makefile` (`make certify-examples-published`, `make certify-examples-candidate`)
- **External Links**: `https://learn.microsoft.com/azure/ai-services/openai/`
- **Verification Tier**: Certified primary example. Covered by installed-wheel validation, offline model mode switching tests, deployment doc tests, and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. The shared certification changes from PR #1136 are merged.
- **Decision**: keep.
- **Reason**: Core Azure AI reference required by the repository scope. Issue #1122 explicitly mandates keeping Azure OpenAI agent examples.

### conversation_memory

- **Directory**: `examples/conversation_memory`
- **Unique Learning Purpose**: Demonstrates multi-turn state persistence using an in-memory checkpointer (`MemorySaver`). Shows how passing a `thread_id` accumulates conversation history across distinct HTTP requests while keeping different threads completely isolated.
- **References**:
  - Tests: `tests/test_conversation_memory_example.py`, `tests/test_example_install_certification.py`, `tests/test_example_model_modes.py`, `tests/test_examples_smoke.py`
  - Docs: `docs/adapter-reference.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `README.ja.md`, `README.ko.md`, `README.zh-CN.md`, `examples/README.md`, `examples/conversation_memory/README.md`, `examples/production_persistent_agent/README.md`, `examples/tool_calling_agent/README.md`
  - Scripts and Tools: `scripts/certify_primary_examples.py`
  - CI Workflows: Primary example certification lane
  - Makefile: `Makefile` (`make certify-examples-published`, `make certify-examples-candidate`)
- **External Links**: `https://langchain-ai.github.io/langgraph/how-tos/memory/manage-conversation-history/`
- **Verification Tier**: Certified primary example. Verified by behavioural unit tests, model mode tests, and installed-wheel import certification.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. The shared certification changes from PR #1136 are merged.
- **Decision**: candidate-replace-by-upstream.
- **Reason**: Per issue #1113, true upstream replacement requires demonstrating parity with the official example's declared PostgreSQL checkpointer and model provider configuration on installed candidate wheels and live Azure. In-memory and Azure Blob substitution evidence (such as the existing fake/Blob adaptation) must be recorded separately and cannot qualify as original parity evidence for deleting custom `conversation_memory`.
- **Evidence Required Before Deletion**:
  - Official upstream conversation baseline running with the declared PostgreSQL checkpointer and provider configuration verified on installed candidate wheels and validated on a live Azure host, matching the repository governing rule. Substituted in-memory or Blob evidence must remain separate.
  - Assertions preserved: history accumulation for identical `thread_id`, strict cross-thread isolation (Alice turns hidden from Bob), state snapshot inspection via `/state`, and deterministic credential-free execution mode.
  - Update references and redirect incoming tutorial links across `README.md`, translations, `Makefile`, `scripts/certify_primary_examples.py`, `examples/tool_calling_agent/README.md`, `examples/production_persistent_agent/README.md`, PR #828's guide, and test suites.

### cosmos_checkpoint_azure

- **Directory**: `examples/cosmos_checkpoint_azure`
- **Unique Learning Purpose**: Demonstrates enterprise checkpointer integration with Azure Cosmos DB using key-based authentication (`COSMOS_KEY` and `AZURE_COSMOS_ENDPOINT`). Shows container configuration, partition key mapping (`/partition_key`), and references Managed Identity configuration as separate operational guidance in its README.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_storage_example_startup.py`
  - Docs: `docs/adapter-reference.md`
  - Canonical README: `examples/README.md`, `examples/cosmos_checkpoint_azure/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/cosmos-db/`
- **Verification Tier**: Unit and smoke tests. Validates startup configuration, environment validation, and module loading without live Cosmos infrastructure.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Demonstrates Azure-native production persistence explicitly protected by issue #1122 acceptance criteria. No upstream official equivalent exists for Azure Cosmos DB.

### durable_async_agent

- **Directory**: `examples/durable_async_agent`
- **Unique Learning Purpose**: Demonstrates running LangGraph workflows inside Azure Durable Functions. Shows how to orchestrate long-running agent tasks that exceed standard Consumption plan HTTP execution limits using an asynchronous poll and status pattern.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-guide.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/durable_async_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/durable/`
- **Verification Tier**: Smoke test verifying graph structure and imports.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Unique Azure serverless architecture pattern explicitly protected by issue #1122 acceptance criteria. Upstream LangGraph has no native Durable Functions concept.

### e2e_app

- **Directory**: `examples/e2e_app`
- **Unique Learning Purpose**: Cloud certification fixture deployed to real Azure Functions (Y1 Consumption plan) during releases and automated end-to-end tests. Validates live health checks, invoke, streaming, and distributed lock coordination against cloud infrastructure.
- **References**:
  - Tests: `tests/e2e/test_langgraph_e2e.py`, `tests/e2e/test_langgraph_lock_e2e.py`, `tests/test_e2e_azure_workflow.py`, `tests/test_host_lanes_workflow.py`, `tests/test_release_workflow_pins.py`
  - Docs: `docs/release_process.md`, `docs/testing.md`
  - Canonical README: `examples/e2e_app/README.md`
  - Scripts and Tools: `tools/run_host_lanes.py`
  - CI Workflows: `.github/workflows/ci-host-lanes.yml`, `.github/workflows/e2e-azure.yml`, `.github/workflows/publish.yml`
  - Makefile: `Makefile` (`make host-lanes`, `make e2e-local`, `make e2e-azure`)
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-scale#consumption-plan`
- **Verification Tier**: Release-gating real-Azure execution of the candidate wheel on the 1.x Y1 path, including two-app lock contention and a separate streaming app. The 2.x and topology lanes are opt-in, not publish gates.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist. Open draft PR #972 proposes a weekly scheduled caller for the Azure certification workflow (`.github/workflows/e2e-azure.yml`) that deploys this fixture.
- **Decision**: keep.
- **Reason**: Essential release-gating fixture. Issue #1122 explicitly forbids deleting end-to-end or certification fixtures simply because they are not public tutorials.

### e2e_durable_app

- **Directory**: `examples/e2e_durable_app`
- **Unique Learning Purpose**: Real-Azure end-to-end deployment fixture for testing Azure Durable Functions orchestration under production cloud conditions.
- **References**:
  - Tests: `tests/azure_optional/test_post_effect_restart.py`, `tests/e2e_durable/test_durable_e2e.py`, `tests/test_e2e_durable_app_graph.py`, `tests/test_e2e_durable_effect_window.py`
  - Docs: `docs/production-guide.md`
  - Canonical README: `examples/e2e_durable_app/README.md`, `examples/e2e_durable_app/evidence-2026-11-28.json`
  - Scripts and Tools: None
  - CI Workflows: Offline graph tests run in baseline CI (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`); cloud deployment runs in `.github/workflows/e2e-azure-durable.yml` (dispatch only, not a release gate)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/durable/durable-functions-overview`
- **Verification Tier**: Offline graph and effect-window tests (`tests/test_e2e_durable_app_graph.py`, `tests/test_e2e_durable_effect_window.py`) run in standard CI and wheel suites; optional cloud deployment runs in `.github/workflows/e2e-azure-durable.yml` (dispatched manually on an owned app; selects `tests/e2e_durable`), plus an independently configured manual post-effect restart probe (`tests/azure_optional/test_post_effect_restart.py`) with documented 2026-11-28 observation evidence.
- **Open PRs and Contributor Claims**: None.
- **Decision**: keep.
- **Reason**: Cloud verification fixture for Durable Functions runtime on Azure.

### e2e_topology_app

- **Directory**: `examples/e2e_topology_app`
- **Unique Learning Purpose**: Opt-in cloud smoke fixture validating storage and lock wiring, unsafe configuration refusal, recovery, and hosted topology warnings on real Azure Functions. Includes documented manual Flex Consumption evidence in `examples/e2e_topology_app/README.md`.
- **References**:
  - Tests: `tests/e2e_topology/test_topology_azure.py`, `tests/test_e2e_azure_workflow.py`, `tests/test_topology_azure_app.py`
  - Docs: `docs/production-guide.md`
  - Canonical README: `examples/e2e_topology_app/README.md`
  - Scripts and Tools: None
  - CI Workflows: Offline build and export tests run in storage-enabled CI jobs (such as `langgraph-min` in `.github/workflows/ci-test.yml`); cloud smoke runs in `.github/workflows/e2e-azure.yml` (opt-in dispatch with `certify_topology`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-networking-options`
- **Verification Tier**: Offline build and export tests (`tests/test_topology_azure_app.py`) run in storage-enabled CI jobs; opt-in cloud smoke deployment runs in `.github/workflows/e2e-azure.yml` when `certify_topology` input is explicitly enabled (release publish workflow leaves it disabled).
- **Open PRs and Contributor Claims**: None.
- **Decision**: keep.
- **Reason**: Retained opt-in topology smoke fixture. Its artifact is not release certification.

### existing_function_app

- **Directory**: `examples/existing_function_app`
- **Unique Learning Purpose**: Teaches attaching LangGraph endpoints to an already existing Azure Functions v2 `FunctionApp` using `LangGraphApp.to_blueprint()`. Demonstrates route coexistence with legacy HTTP triggers and shared app settings.
- **References**:
  - Tests: `tests/test_existing_function_app_example.py`, `tests/test_reference_entra_policy.py`, `tests/test_reference_turnover_probe.py`
  - Docs: `docs/evidence/functions-foundry-996.txt`, `docs/functions-foundry-measurement.md`, `docs/tutorial-5-min.md`, `docs/usage.md`
  - Canonical README: `README.md`, `examples/existing_function_app/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-reference-python`
- **Verification Tier**: Unit tests asserting blueprint route registration, entra policy validation, and handler coexistence.
- **Open PRs and Contributor Claims**: None.
- **Decision**: keep.
- **Reason**: Core blueprint explicitly protected by issue #1122 acceptance criteria ("existing-app Blueprint... where no equivalent remains").

### local_curl

- **Directory**: `examples/local_curl`
- **Unique Learning Purpose**: Provides shell scripts (`health.sh`, `invoke.sh`, `stream.sh`, `platform_run.sh`) for testing local and deployed Function Apps directly from the terminal without writing client code.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `docs/tutorial-5-min.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/local_curl/README.md`
  - Scripts and Tools: `examples/local_curl/health.sh`, `examples/local_curl/invoke.sh`, `examples/local_curl/platform_run.sh`, `examples/local_curl/stream.sh`
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://curl.se/docs/manpage.html`
- **Verification Tier**: Smoke tests checking script file existence and executable permissions (`0o111`) without running shell syntax checks.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: merge.
- **Reason**: It is a collection of helper scripts rather than a standalone LangGraph application. Candidate for migration to shared developer tooling in `scripts/` or `tools/`.
- **Evidence Required Before Deletion or Move**:
  - Preserve terminal curl examples in `docs/tutorial-5-min.md` and `docs/production-guide.md`.
  - Migrate scripts to `scripts/` or equivalent shared location while preserving environment variable overrides (`BASE`, `FUNCTION_KEY`, `GRAPH`, `PAYLOAD`).
  - Update smoke tests and docs references.

### maintenance_timer

- **Directory**: `examples/maintenance_timer`
- **Unique Learning Purpose**: Demonstrates a standalone Azure Timer Trigger that resets stale busy-thread records in Azure Table Storage (`AzureTableThreadStore.reset_stale_locks`), preventing abandoned threads from remaining permanently locked after worker host crashes.
- **References**:
  - Tests: `tests/test_maintenance_example_settings.py`, `tests/test_storage_example_startup.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-guide.md`
  - Canonical README: `examples/README.md`, `examples/maintenance_timer/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-bindings-timer`
- **Verification Tier**: Unit tests asserting timer binding settings and startup configuration.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Unique Azure operational feature for automated lease recovery and background maintenance.

### managed_identity_storage

- **Directory**: `examples/managed_identity_storage`
- **Unique Learning Purpose**: Teaches connecting LangGraph checkpointers to Azure Blob and Azure Table Storage using Entra ID Managed Identity (`DefaultAzureCredential`), completely eliminating storage keys and connection strings from configuration.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_storage_example_startup.py`, `tests/test_storage_troubleshooting_docs.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-backend-decision.md`, `docs/production-reference.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `examples/README.md`, `examples/managed_identity_storage/README.md`, `examples/conversation_memory/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/active-directory/managed-identities-azure-resources/overview`, `https://learn.microsoft.com/azure/azure-functions/manage-connections?tabs=host&pivots=functions-auth-identity`, `https://learn.microsoft.com/azure/azure-functions/deployment-zip-push`, `https://learn.microsoft.com/azure/azure-functions/flex-consumption-how-to#configure-deployment-settings`
- **Verification Tier**: Unit and smoke tests validating credential fallback, environment validation, and startup behavior.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Enterprise security baseline explicitly protected by issue #1122 acceptance criteria ("Keep... Managed Identity... where no equivalent remains").

### observability_app_insights

- **Directory**: `examples/observability_app_insights`
- **Unique Learning Purpose**: Teaches integrating Azure Application Insights with `LoggingRunObserver` to capture run telemetry, wall-clock duration (`duration_ms`), correlation IDs, error types, and execution outcomes (the observer records no model token metrics).
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_observability_example_transcript.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-guide.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/observability_app_insights/README.md`, `examples/run_observer_offline_proof/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-monitor/app/app-insights-overview`, `https://github.com/yeongseon/azure-functions-logging-python`
- **Verification Tier**: Unit test asserting telemetry transcript output and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Explicitly protected by issue #1122 acceptance criteria ("Keep... observability... where no equivalent remains").

### official_langgraph_basic

- **Directory**: `examples/official_langgraph_basic`
- **Unique Learning Purpose**: Serves as the primary upstream compatibility benchmark. Replicates the official LangGraph StateGraph quickstart on Azure Functions with minimal glue code.
- **References**:
  - Tests: `tests/test_example_install_certification.py`, `tests/test_examples_smoke.py`, `tests/test_localized_readme_entry.py`, `tests/test_official_langgraph_basic_example.py`, `tests/test_parity_functional_task.py`, `tests/test_shared_parity.py`, `tests/test_upstream_certification.py`
  - Docs: `docs/functions-foundry-measurement.md`, `docs/packaging-decision.md`, `docs/python-315-probe.md`, `docs/testing.md`
  - Canonical README: `README.md`, `README.ja.md`, `README.ko.md`, `README.zh-CN.md`, `examples/README.md`, `examples/official_langgraph_basic/README.md`, `examples/official_langgraph_conversation/README.md`, `examples/existing_function_app/README.md`
  - Scripts and Tools: `scripts/certify_parity.py`, `scripts/certify_primary_examples.py`, `scripts/certify_upstream_examples.py`, `scripts/certify_upstream_host.py`, `scripts/parity_cases/functional_task.py`, `scripts/parity_cases/interrupt_resume.py`, `scripts/parity_cases/streaming_updates.py`, `scripts/parity_report.py`, `scripts/upstream_baselines/basic.py`
  - CI Workflows: Primary example certification and installed-wheel suites (`.github/workflows/ci-test.yml`)
  - Makefile: `Makefile` (`make certify-examples-published`, `make certify-examples-candidate`, `make validate-official-examples`)
- **External Links**: `https://docs.langchain.com/oss/python/langgraph/graph-api-state`, `https://github.com/langchain-ai/docs`, `https://github.com/langchain-ai/docs/blob/42bc913ad89c7f288667184ae9fc485d9fa28023/src/snippets/code-samples/langgraph-graph-api-state-define-py.mdx`
- **Verification Tier**: Verified upstream benchmark. Validated on source tree and installed candidate wheels in automated CI suites; local Functions host execution via Core Tools is opt-in (`--local-host` flag in `scripts/certify_primary_examples.py`). Includes documented one-off manual Azure deployments (2026-11-05 and 2026-11-26 re-verification), which are separate historical evidence and not part of an automated Azure CI or release gate.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. PRs #1136, #1142 and #1144 are merged; their certification, Python 3.15 probe and compatibility documentation are current state.
- **Decision**: keep.
- **Reason**: The official reference baseline for all upstream compatibility verification.

### official_langgraph_conversation

- **Directory**: `examples/official_langgraph_conversation`
- **Unique Learning Purpose**: Official upstream benchmark for multi-turn conversation. Adapts the official LangChain memory tutorial to Azure Functions with `AzureBlobCheckpointSaver` on local Azurite, using `InMemorySaver` for the offline baseline, and includes recorded 2026-11-26 live Azure verification. (The upstream documentation snippet used PostgreSQL).
- **References**:
  - Tests: `tests/test_example_install_certification.py`, `tests/test_official_langgraph_conversation_example.py`, `tests/test_upstream_certification.py`
  - Docs: `docs/functions-foundry-measurement.md`
  - Canonical README: `examples/README.md`, `examples/official_langgraph_conversation/README.md`, `examples/official_langgraph_conversation/UPSTREAM_LICENSE`, `examples/official_langgraph_basic/README.md`
  - Scripts and Tools: `scripts/certify_primary_examples.py`, `scripts/certify_upstream_examples.py`, `scripts/certify_upstream_host.py`, `scripts/upstream_baselines/conversation.py`, `examples/official_langgraph_cases.json`
  - CI Workflows: Primary example certification lanes (`.github/workflows/ci-test.yml`)
  - Makefile: `Makefile` (`make certify-examples-published`, `make certify-examples-candidate`, `make validate-official-examples`)
- **External Links**: `https://docs.langchain.com/oss/python/langgraph/add-memory`, `https://github.com/langchain-ai/docs/blob/15c95b5f33287dff462acb53e1f34aaed69d5c21/src/oss/langgraph/add-memory.mdx`, `https://github.com/langchain-ai/docs/blob/15c95b5f33287dff462acb53e1f34aaed69d5c21/LICENSE`
- **Verification Tier**: Certified upstream benchmark on installed wheels in automated CI suites; local Azurite Functions host execution is opt-in (`--local-host` flag in `scripts/certify_primary_examples.py`). Includes a documented one-off manual Azure deployment (2026-11-26), which is separate historical evidence and not part of an automated Azure CI or release gate.
- **Open PRs and Contributor Claims**: None identified. PRs #1136 and #1144 are merged; shared certification and compatibility documentation must remain synchronized with any future consolidation.
- **Decision**: keep.
- **Reason**: Retained upstream-derived conversation adaptation with fake-model/Blob evidence, not original Postgres/provider parity; see the [compatibility matrix](upstream-compatibility.md#conversation-memory-with-postgres-conversation-postgres).

### openapi_bridge

- **Directory**: `examples/openapi_bridge`
- **Unique Learning Purpose**: Demonstrates isolated wiring of `azure-functions-langgraph` into `azure-functions-openapi` via `register_with_openapi()`, forwarding route metadata, Pydantic schemas, and endpoint descriptions without requiring live LLM credentials.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `docs/changelog.md`
  - Canonical README: `examples/README.md`, `examples/openapi_bridge/README.md`, `examples/tool_calling_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://pypi.org/project/azure-functions-openapi/`, `https://github.com/yeongseon/azure-functions-openapi-python`
- **Verification Tier**: Interoperability unit tests and smoke tests. Validates route metadata forwarding, schema conversion, and graceful import degradation.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Explicitly protected by issue #1122 acceptance criteria ("Keep... OpenAPI... where no equivalent remains").

### persistent_agent_blob_table

- **Directory**: `examples/persistent_agent_blob_table`
- **Unique Learning Purpose**: Demonstrates state persistence combining Azure Blob Storage for checkpoint state payloads with Azure Table Storage for Platform thread metadata, retaining the default in-process lock for native execution.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_storage_example_startup.py`
  - Docs: `docs/changelog.md`, `docs/troubleshooting.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/persistent_agent_blob_table/README.md`, `examples/conversation_memory/README.md`, `examples/managed_identity_storage/README.md`, `examples/platform_thread_isolation/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/storage/`
- **Verification Tier**: Unit startup tests and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Practical multi-service storage pattern for production serverless deployments.

### platform_compat_sdk

- **Directory**: `examples/platform_compat_sdk`
- **Unique Learning Purpose**: Demonstrates the LangGraph Platform compatibility layer (`platform_compat=True`). Enables official LangGraph Cloud/Studio SDK clients (`langgraph_sdk.get_client`) to interact directly with Azure Functions HTTP endpoints.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_platform_sdk_example.py`
  - Docs: `docs/adapter-reference.md`, `docs/changelog.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `examples/README.md`, `examples/platform_compat_sdk/README.md`, `examples/local_curl/README.md`, `examples/platform_thread_isolation/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://langchain-ai.github.io/langgraph/cloud/`, `https://pypi.org/project/langgraph-sdk/`
- **Verification Tier**: Unit tests driving SDK client interaction and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Explicitly protected by issue #1122 acceptance criteria ("Keep... Platform SDK... where no equivalent remains").

### platform_thread_isolation

- **Directory**: `examples/platform_thread_isolation`
- **Unique Learning Purpose**: Demonstrates per-thread state separation with sequential blocking SDK requests under the Platform compatibility layer. It does not demonstrate concurrent invocation safety or authenticated ownership.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_platform_thread_isolation_example.py`
  - Docs: None
  - Canonical README: `examples/README.md`, `examples/platform_thread_isolation/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://langchain-ai.github.io/langgraph/concepts/persistence/`
- **Verification Tier**: Dedicated behavioural tests verifying repeated-thread continuation and distinct-thread state separation using sequential requests.
- **Open PRs and Contributor Claims**: None.
- **Decision**: keep.
- **Reason**: Protects state separation between thread IDs. Thread separation is not authenticated tenant ownership; applications must authorize access.

### postgres_checkpoint_production

- **Directory**: `examples/postgres_checkpoint_production`
- **Unique Learning Purpose**: Teaches connecting LangGraph checkpointers to Azure Database for PostgreSQL in production. Demonstrates connection pooling, SSL parameters, and migration handling.
- **References**:
  - Tests: `tests/test_postgres_example_settings.py`, `tests/test_storage_troubleshooting_docs.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-backend-decision.md`, `docs/troubleshooting.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/postgres_checkpoint_production/README.md`, `examples/conversation_memory/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/postgresql/`, `https://www.psycopg.org/`
- **Verification Tier**: Unit tests validating settings parsing, SSL configuration, and troubleshooting documentation.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Azure-native production persistence reference explicitly protected by issue #1122 acceptance criteria.

### production_auth

- **Directory**: `examples/production_auth`
- **Unique Learning Purpose**: Demonstrates per-graph host authorization levels on Azure Functions (`AuthLevel.FUNCTION` application default, protected health endpoint via `health_auth_level=AuthLevel.FUNCTION`, and per-graph overrides allowing anonymous demo endpoints).
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/production_auth/README.md`
  - Scripts and Tools: `examples/production_auth/verify.sh` (bundled verification script)
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-bindings-http-webhook-trigger#authorization-keys`
- **Verification Tier**: Smoke test verifying module structure, graph compilation, and required example files.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Explicitly protected by issue #1122 acceptance criteria ("Keep... auth... where no equivalent remains").

### production_persistent_agent

- **Directory**: `examples/production_persistent_agent`
- **Unique Learning Purpose**: The flagship end-to-end production architecture reference. Combines Azure OpenAI, Azure Blob Storage checkpointer for durable graph checkpoints, optional Azure Table Storage Platform thread store for metadata and run locks, Application Insights observability, and function key authentication into one unified deployment blueprint.
- **References**:
  - Tests: `tests/e2e_reference/test_reference.py`, `tests/test_documentation_contracts.py`, `tests/test_example_install_certification.py`, `tests/test_example_model_modes.py`, `tests/test_examples_smoke.py`, `tests/test_production_persistent_agent_example.py`, `tests/test_production_reference_docs.py`, `tests/test_production_reference_example.py`, `tests/test_sqlite_walkthrough.py`, `tests/test_storage_example_startup.py`, `tests/test_storage_troubleshooting_docs.py`, `tests/test_table_integration_workflow.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-reference.md`, `docs/troubleshooting.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `README.ja.md`, `README.ko.md`, `README.zh-CN.md`, `examples/README.md`, `examples/production_persistent_agent/README.md`, `examples/platform_thread_isolation/README.md`, `examples/sqlite_checkpoint_local/README.md`
  - Scripts and Tools: `scripts/certify_primary_examples.py`
  - CI Workflows: `.github/workflows/ci-table-integration.yml`, `examples-published-onboarding` and `examples-candidate-wheel` in `.github/workflows/ci-test.yml`
  - Makefile: `Makefile` (`make test-table`, `make certify-examples-published`, `make certify-examples-candidate`)
- **External Links**: `https://learn.microsoft.com/azure/architecture/`
- **Verification Tier**: Azurite integration, installed-wheel checks and behavioural tests. Documented 2026-11-24 Flex Consumption and 2026-11-26 worker-turnover observations (`docs/production-reference.md`) are separate manual runs outside release certification, not a general production guarantee.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. The shared certification changes from PR #1136 are merged.
- **Decision**: keep.
- **Reason**: Primary production blueprint for enterprise deployments, referenced throughout repo documentation and CI.

### run_observer

- **Directory**: `examples/run_observer`
- **Unique Learning Purpose**: Demonstrates implementing custom `RunObserver` lifecycle hooks (`on_run_started`, `on_run_completed`, `on_run_failed`, `on_run_rejected`) for custom auditing, compliance logging, and external telemetry dispatch.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-guide.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/run_observer/README.md`, `examples/observability_app_insights/README.md`, `examples/run_observer_offline_proof/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://docs.python.org/3/library/logging.html`
- **Verification Tier**: Unit tests verifying hook invocations and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Canonical developer documentation for the library's observability extension points.

### run_observer_offline_proof

- **Directory**: `examples/run_observer_offline_proof`
- **Unique Learning Purpose**: Offline harness checking payload redaction in built-in `LoggingRunObserver` records. It does not establish redaction of all application or host logs: the host error log can contain the canary and traceback.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_run_observer_offline_proof_example.py`
  - Docs: None
  - Canonical README: `examples/README.md`, `examples/run_observer_offline_proof/README.md`
  - Scripts and Tools: `examples/run_observer_offline_proof/proof.py`
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/compliance/`
- **Verification Tier**: Comprehensive offline mutation tests in `tests/test_run_observer_offline_proof_example.py`.
- **Open PRs and Contributor Claims**: None.
- **Decision**: move-to-tests.
- **Reason**: It is a security and privacy proof harness, not a user-facing tutorial application. Issue #1122 specifically identifies it as a candidate for test fixture migration.
- **Evidence Required Before Deletion or Move**:
  - Migrate `proof.py` into `tests/fixtures/` or directly into `tests/test_run_observer_offline_proof_example.py`.
  - Assertions preserved: canary string flows through responses but is absent from logs, raw exception messages with canaries are suppressed while exception class names are preserved, mutation tests fail when observer leaks payload via message, `exc_info` (traceback), or `extra` dict attributes (`_LeakyObserver`, `_ExcInfoLeakyObserver`, `_ExtraLeakyObserver`), and correlation fields (`run_id`, `thread_id`, `graph_name`, `endpoint`, `status`, `reason`) remain intact.
  - Update test imports and canonical `examples/README.md` references.

### run_observer_otel

- **Directory**: `examples/run_observer_otel`
- **Unique Learning Purpose**: Demonstrates instrumenting LangGraph runs with the industry-standard OpenTelemetry SDK, mapping graph run contexts into OpenTelemetry spans and trace attributes.
- **References**:
  - Tests: `tests/test_examples_smoke.py`
  - Docs: `docs/adapter-reference.md`
  - Canonical README: `examples/run_observer_otel/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://opentelemetry.io/docs/languages/python/`
- **Verification Tier**: Unit tests asserting trace export and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Core vendor-neutral observability recipe.

### service_bus_agent

- **Directory**: `examples/service_bus_agent`
- **Unique Learning Purpose**: Demonstrates event-driven execution through a Service Bus queue trigger rather than an HTTP graph endpoint. The app still exposes anonymous `GET /api/health`; it is not an HTTP-free deployment.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_storage_example_startup.py`
  - Docs: `docs/adapter-reference.md`, `docs/production-guide.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/service_bus_agent/README.md`, `examples/service_bus_sessions/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/azure-functions/functions-bindings-service-bus-trigger`
- **Verification Tier**: Unit tests checking trigger startup configuration and smoke tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Event-driven queue integration pattern explicitly protected by issue #1122 acceptance criteria ("Keep... Service Bus... where no equivalent remains").

### service_bus_sessions

- **Directory**: `examples/service_bus_sessions`
- **Unique Learning Purpose**: Demonstrates Service Bus session-to-thread mapping. Broker session ownership provides ordering within a session; checkpoint ownership, retry idempotency, and other writers still require application-level policy. Unit dispatch tests do not certify cross-instance FIFO execution.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_service_bus_sessions_example.py`, `tests/test_storage_example_startup.py`
  - Docs: `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/service_bus_sessions/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://learn.microsoft.com/azure/service-bus-messaging/message-sessions`
- **Verification Tier**: Unit tests verifying topology configuration and session-to-thread dispatching.
- **Open PRs and Contributor Claims**: None.
- **Decision**: keep.
- **Reason**: Advanced cloud integration pattern with no upstream equivalent.

### simple_agent

- **Directory**: `examples/simple_agent`
- **Unique Learning Purpose**: The canonical minimal Quickstart. Exposes a stateless two-node StateGraph through `/api/graphs/simple_agent/invoke` and `/api/graphs/simple_agent/stream`, with no model credentials or application checkpoint storage. State inspection is not part of this Quickstart.
- **References**:
  - Tests: `tests/test_azure_openai_deploy_docs.py`, `tests/test_default_path_release_line.py`, `tests/test_deployment_walkthrough.py`, `tests/test_examples_smoke.py`, `tests/test_host_smoke_lifecycle.py`, `tests/test_native_troubleshooting_docs.py`, `tests/test_onboarding_baseline.py`, `tests/test_tutorial_smoke.py`
  - Docs: `docs/adapter-reference.md`, `docs/api-boundary.md`, `docs/deployment.md`, `docs/development.md`, `docs/examples/simple_agent.md`, `docs/getting-started.md`, `docs/index.md`, `docs/installation.md`, `docs/llms.txt`, `docs/onboarding-baseline.md`, `docs/production-backend-decision.md`, `docs/testing.md`, `docs/troubleshooting.md`, `docs/tutorial-5-min.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/simple_agent/README.md`, `examples/azure_openai_agent/README.md`
  - Scripts and Tools: `tools/run_host_smoke.py`, `tools/smoke_tutorial.sh`
  - CI Workflows: `host-smoke` in `.github/workflows/ci-test.yml`, plus standard test suites and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: `Makefile` (`make host-smoke`)
- **External Links**: `https://langchain-ai.github.io/langgraph/`
- **Verification Tier**: Extensive beginner walkthrough tests, tutorial smoke tests, and onboarding contract suites.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. Tutorial cleanup PR #1139 is merged.
- **Decision**: keep.
- **Reason**: The single minimal Quickstart required by issue #1122 acceptance criteria ("Keep one minimal Quickstart...").

### sqlite_checkpoint_local

- **Directory**: `examples/sqlite_checkpoint_local`
- **Unique Learning Purpose**: Teaches local persistent state development using SQLite checkpointer (`SqliteSaver`). Allows testing multi-turn memory without connecting to Azure storage resources.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_sqlite_persistence_demo.py`, `tests/test_sqlite_walkthrough.py`
  - Docs: `docs/adapter-reference.md`, `docs/changelog.md`
  - Canonical README: `examples/README.md`, `examples/sqlite_checkpoint_local/README.md`, `examples/conversation_memory/README.md`, `examples/production_persistent_agent/README.md`
  - Scripts and Tools: None
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://www.sqlite.org/docs.html`
- **Verification Tier**: Behavioural walkthrough tests driving SQLite checkpoint creation and state queries.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: keep.
- **Reason**: Zero-cloud local persistence recipe for rapid development.

### streaming_authorization

- **Directory**: `examples/streaming_authorization`
- **Unique Learning Purpose**: Demonstrates securing HTTP streaming endpoints via a custom `authorize` callback. Validates caller authorization once per request before execution starts (revocation affects subsequent requests, not active streams) using demo tokens and return codes (401 unauthenticated, 403 denied with sanitized error JSON, 200 admitted).
- **References**:
  - Tests: `tests/contracts/api_baseline.json`, `tests/streaming_auth_support.py`, `tests/test_api_contract.py`, `tests/test_examples_smoke.py`, `tests/test_streaming_authorization.py`, `tests/test_streaming_authorization_example.py`, `tests/test_streaming_authorization_lifetime.py`
  - Docs: `docs/api-boundary.md`, `docs/api-contract-gate.md`, `docs/api-inventory.json`, `docs/api-inventory.md`, `docs/api.md`, `docs/architecture.md`, `docs/security.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/streaming_authorization/README.md`
  - Scripts and Tools: `tools/api_contract.py`, `tools/public_api_inventory.py`
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events`
- **Verification Tier**: Deep contract and lifetime regression tests asserting that the authorization callback runs exactly once before stream execution, admitted streams continue after subsequent policy changes, unauthenticated requests return 401, unauthorized requests return sanitized 403, and abandoned responses never acquire resources.
- **Open PRs and Contributor Claims**: Contributor-reserved issue #818 has an active contributor claim pending for an offline streaming walkthrough. This inventory and future consolidation must keep clear of that scope.
- **Decision**: keep.
- **Reason**: Security architecture reference for authenticated streaming endpoints.

### tool_calling_agent

- **Directory**: `examples/tool_calling_agent`
- **Unique Learning Purpose**: Teaches agent tool calling loops with Azure OpenAI and a hand-rolled `ToolNode`. Includes the optional OpenAPI bridge wiring so tool-enabled endpoints show up in generated OpenAPI schemas.
- **References**:
  - Tests: `tests/test_example_install_certification.py`, `tests/test_example_model_modes.py`, `tests/test_examples_smoke.py`, `tests/test_tool_calling_agent_example.py`
  - Docs: `docs/adapter-reference.md`, `mkdocs.yml`
  - Canonical README: `README.md`, `README.ja.md`, `README.ko.md`, `README.zh-CN.md`, `examples/README.md`, `examples/tool_calling_agent/README.md`, `examples/openapi_bridge/README.md`
  - Scripts and Tools: `scripts/certify_primary_examples.py`
  - CI Workflows: Primary example certification lane
  - Makefile: `Makefile` (`make certify-examples-published`, `make certify-examples-candidate`)
- **External Links**: `https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-quickstart-graph-py.mdx`
- **Verification Tier**: Certified primary example. behavioural tests assert tool execution and argument passing using deterministic fake mode.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in its proposed guide and requires its README to exist. The shared certification changes from PR #1136 are merged.
- **Decision**: candidate-replace-by-upstream.
- **Reason**: Candidate for replacement by the official LangGraph calculator tools example (`calculator-tools` in `examples/official_langgraph_cases.json`). However, per issue #1112, true upstream replacement requires demonstrating tool-calling parity with the official declared provider on installed candidate wheels and live Azure. Fake-model regression runs must be recorded separately as `substituted-partial` and cannot qualify as original provider parity evidence for deleting custom `tool_calling_agent`.
- **Evidence Required Before Deletion**:
  - The upstream replacement (`calculator-tools`) must pass verified execution with its declared provider on installed wheels and live Azure host, matching the repository governing rule. Substituted fake-model evidence cannot qualify.
  - Assertions preserved: tool executes exactly once with expected arguments (`lookup_order(order_id="A1001")`), tool output flows into final answer, and optional OpenAPI bridge integration is preserved.
  - References updated and incoming links redirected across `README.md`, translations, `Makefile`, `scripts/certify_primary_examples.py`, `examples/openapi_bridge/README.md`, PR #828's guide, and test suites.

### true_streaming_agent

- **Directory**: `examples/true_streaming_agent`
- **Unique Learning Purpose**: Demonstrates incremental HTTP delivery with `StreamingLangGraphApp`, contrasting with standard buffered SSE. The deterministic graph emits chunks, not live LLM tokens; token-provider parity is not claimed.
- **References**:
  - Tests: `examples/true_streaming_agent/test_client.py`, `tests/e2e/test_true_streaming_e2e.py`, `tests/test_examples_smoke.py`, `tests/test_release_workflow_pins.py`, `tests/test_true_streaming_example.py`
  - Docs: `docs/adapter-reference.md`, `docs/roadmap.md`, `docs/testing-streaming-parity.md`, `docs/usage.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/true_streaming_agent/README.md`, `examples/official_langgraph_basic/README.md`, `examples/streaming_authorization/README.md`
  - Scripts and Tools: `tools/run_host_smoke.py`
  - CI Workflows: `.github/workflows/e2e-azure.yml`, `.github/workflows/publish.yml`, `host-smoke` in `.github/workflows/ci-test.yml`
  - Makefile: `Makefile` (`make host-smoke`, `make e2e-azure`, `make example-sse-client`, `make example-sse-client-check`)
- **External Links**: `https://asgi.readthedocs.io/`
- **Verification Tier**: Release-gating cloud end-to-end verification in `.github/workflows/e2e-azure.yml` called by `.github/workflows/publish.yml`, plus dedicated unit tests.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist. Open draft PR #972 proposes weekly execution of the Azure certification workflow (`.github/workflows/e2e-azure.yml`) that deploys this fixture; contributor-reserved issue #818 proposes an offline streaming walkthrough referencing `true_streaming_agent`'s client disconnect contract.
- **Decision**: keep.
- **Reason**: Core streaming differentiator explicitly protected by issue #1122 acceptance criteria ("Keep... true HTTP streaming... where no equivalent remains").

### versioned_output_agent

- **Directory**: `examples/versioned_output_agent`
- **Unique Learning Purpose**: Teaches the output schema difference between default (v1) responses and opt-in `version="v2"` responses. Proves backward compatibility and schema stability across API versions.
- **References**:
  - Tests: `tests/test_examples_smoke.py`, `tests/test_versioned_output_example.py`
  - Docs: `docs/usage.md`, `mkdocs.yml`
  - Canonical README: `examples/README.md`, `examples/versioned_output_agent/README.md`
  - Scripts and Tools: `examples/versioned_output_agent/compare_shapes.py`
  - CI Workflows: Run in standard test suites (`.github/workflows/ci-test.yml`) and release wheel suite (`wheel-tests` in `.github/workflows/publish.yml`)
  - Makefile: None
- **External Links**: `https://langchain-ai.github.io/langgraph/reference/streaming/`
- **Verification Tier**: Offline behavioural tests comparing v1 flat state against v2 wrapped `StreamPart` structures.
- **Open PRs and Contributor Claims**: Active contributor PR #828 links to this example in `docs/examples/index.md` and requires its README to exist.
- **Decision**: candidate-replace-by-upstream.
- **Reason**: Candidate for consolidation into unit tests or upstream v2 streaming cases.
- **Evidence Required Before Deletion or Move**:
  - Verified upstream v2 streaming replacement demonstrated on installed candidate wheels and validated on a live Azure host, matching the repository governing rule.
  - Assertions preserved: v1 flat state shape in `invoke` (`{"output": ...}`), v2 wrapped shape in `invoke` (`{"output": {"value": ..., "interrupts": []}}`), v1 bare state snapshots in `stream`, v2 stream parts in `stream` (`{"type": "values", "ns": [], "data": ..., "interrupts": []}`), equivalence of inner payload data between v1 and v2, and rejection of invalid version strings with status 422.
  - Update references in `docs/usage.md`, `mkdocs.yml`, and `examples/README.md`, keeping PR #828's example navigation intact.
