# Examples

`azure-functions-langgraph` keeps a growing set of smoke-tested examples. Each example is a standalone Azure Functions app — see the README in each directory for local setup instructions.

| Role | Path | Description |
| --- | --- | --- |
| Minimal | [`simple_agent`](simple_agent/) | Two-node greeting agent with sequential edges (deterministic, no LLM). |
| Official-example adaptation | [`official_langgraph_basic`](official_langgraph_basic/) | A graph copied verbatim from the official LangGraph "Define and update state" guide, hosted with minimal wiring changes (a registration shim); upstream baseline, wiring diff and attribution included (deterministic, no LLM). |
| Official memory adaptation | [`official_langgraph_conversation`](official_langgraph_conversation/) | Pinned official memory graph with unchanged node/edges/schema, separate fake-model and durable Blob wiring; local published/candidate wheel auth, continuity and isolation evidence, plus a one-off manual Azure verification (2026-11-26). No Azure CI step or release gate. |
| **Real agent — start here** | [`azure_openai_agent`](azure_openai_agent/) ⭐ | **Recommended after Quick Start.** LangGraph agent backed by a real Azure OpenAI deployment; API-key and Managed Identity paths, deterministic fake-model fallback for CI. One app hosts three graphs on one model setup: the stateless `azure_openai_agent`, `conversation_agent` (adds a checkpointer: same `thread_id` continues a conversation, a different one is isolated; in-memory) and `tool_calling_agent` (adds a tool loop; tools are your own code in `tools.py`; OpenAPI/Swagger bridge wired in). |
| **Production persistence — capstone** | [`production_persistent_agent`](production_persistent_agent/) ⭐ | **The durable-production delta after `azure_openai_agent`.** Real Azure OpenAI agent whose per-`thread_id` memory survives restarts and scale-out on an Azure Blob checkpointer; Managed Identity in prod, Azurite locally. Azurite-backed persistence test; fake-model fallback for CI. |
| Platform SDK | [`platform_compat_sdk`](platform_compat_sdk/) ⭐ | `platform_compat=True` host driven by the official `langgraph-sdk` client, including a second `notebook_agent` graph showing same-thread continuity vs distinct-thread isolation (state separation, not authenticated ownership; in-memory). Experimental. |
| Backend / identity variants | [`production_persistent_agent`](production_persistent_agent/README.md#settings-variants) | Blob + Table, Managed Identity, SQLite, Postgres and Cosmos DB are settings variants of the production reference (`LANGGRAPH_CHECKPOINT_BACKEND`, copy-paste snippets). |
| Versioned output and async mode | [`versioned_output_agent`](versioned_output_agent/) | Also hosts a second `async_agent` graph (`async def` nodes served with `async_mode=True` → `await ainvoke`/`astream`). Opt into LangGraph's `version="v2"` unified `GraphOutput` / `StreamPart` shapes via the request contract; `compare_shapes.py` prints v1 vs v2 side by side offline. |
| Observability | [`observability_app_insights`](observability_app_insights/) | Ship run telemetry to Azure Application Insights with the built-in `LoggingRunObserver`, plus how to write a custom `RunObserver` and wire `OTelRunObserver` spans; structured safe fields plus copy-pasteable KQL queries for run count, latency, error rate, and thread correlation. |
| Maintenance timer | [`maintenance_timer`](maintenance_timer/) | Timer Trigger that resets stale run locks on `AzureTableThreadStore`. |
| Service Bus trigger | [`service_bus_agent`](service_bus_agent/) | Drive a graph from an Azure Service Bus **queue** message via `register_service_bus` — one `invoke` per message, exceptions not swallowed. `SERVICE_BUS_SESSIONS=true` binds a session-enabled queue (`session=True`); `session_demo.py` is an offline, synthetic-message demo of session id → checkpoint `thread_id`, rejected topologies, and broker ordering vs package locks vs at-least-once delivery. |
| True HTTP streaming | [`true_streaming_agent`](true_streaming_agent/) | Opt into **true** incremental SSE with `StreamingLangGraphApp` — each `event: data` frame flushed as the graph produces it, over the FastAPI/ASGI transport (`streaming` extra, runtime 4.34.1+). `authz_demo.py` adds an offline allowed-versus-denied comparison for the `StreamingLangGraphApp(authorize=...)` hook: a denied request (401/403) never starts the graph, and a function key is not user/thread ownership. |
| Durable async runs | [`durable_async_agent`](durable_async_agent/) | Opt into an **experimental** Durable Functions-backed async run lifecycle with `LangGraphApp(async_runs="durable")` — `POST graphs/{name}/runs` returns `202` with a run id, `GET runs/{run_id}` polls status, `POST runs/{run_id}/cancel` requests termination. Graph runs in a Durable **activity** (never the orchestrator). `durable` extra. |

## Release and e2e fixtures (not tutorials)

These directories are deployed or driven by the release and end-to-end workflows.
They are **fixtures, not onboarding examples**: do not copy them as a starting
point, and keep their paths stable because workflows and tests reference them.

| Fixture | Used by |
| --- | --- |
| [`e2e_app`](e2e_app/) | Real-Azure release gate and local e2e (`make e2e-local`, `make e2e-azure`) |
| [`e2e_durable_app`](e2e_durable_app/) | Dispatch-only durable cloud e2e workflow |
| [`e2e_topology_app`](e2e_topology_app/) | Opt-in network-topology cloud smoke |

## Consolidated examples (old paths)

These directories were merged into a retained example and deleted. Old GitHub
URLs for them no longer resolve (GitHub does not redirect deleted paths); use the
replacement locations below.

| Old path | Now in |
| --- | --- |
| `local_curl/` | [`simple_agent`](simple_agent/README.md#against-a-deployed-function-app) (health/invoke/stream) and [`platform_compat_sdk`](platform_compat_sdk/README.md#verify-with-curl) (Platform flow) |
| `run_observer/`, `run_observer_otel/` | [`observability_app_insights`](observability_app_insights/README.md#writing-your-own-observer) (custom observer and OpenTelemetry spans) |
| `service_bus_sessions/` | [`service_bus_agent`](service_bus_agent/README.md#session-enabled-queue-option) (`SERVICE_BUS_SESSIONS=true`, `session_demo.py`) |
| `platform_thread_isolation/` | [`platform_compat_sdk`](platform_compat_sdk/README.md#thread-isolation) |
| `async_agent/` | [`versioned_output_agent`](versioned_output_agent/README.md#async-mode-asyncagent) (`async_graph.py`, `async_mode=True`) |
| `persistent_agent_blob_table/`, `managed_identity_storage/` | [`production_persistent_agent`](production_persistent_agent/README.md#settings-variants) (Blob + Table connection string; Managed Identity incl. the partial-identity guard) |
| `openapi_bridge/` | [`azure_openai_agent`](azure_openai_agent/README.md#openapi--swagger-ui) (`register_with_openapi`, minimal snippet; interop covered by `tests/test_openapi_real_companion_interop.py`) |
| `conversation_memory/`, `tool_calling_agent/` | [`azure_openai_agent`](azure_openai_agent/README.md) (`conversation_agent` and `tool_calling_agent` graphs in the same app; same route names; `conversation_graph.py`, `tool_graph.py`, `tools.py`) |
| `postgres_checkpoint_production/` | [`production_persistent_agent`](production_persistent_agent/README.md#postgres) (`LANGGRAPH_CHECKPOINT_BACKEND=postgres`) |
| `cosmos_checkpoint_azure/` | [`production_persistent_agent`](production_persistent_agent/README.md#cosmos-db-experimental) (`LANGGRAPH_CHECKPOINT_BACKEND=cosmos`) |
| `sqlite_checkpoint_local/` | [`production_persistent_agent`](production_persistent_agent/README.md#sqlite-local-development-only) (`LANGGRAPH_CHECKPOINT_BACKEND=sqlite`; restart persistence is tested) |
| `production_auth/` | [`production_persistent_agent`](production_persistent_agent/README.md#per-graph-host-authorization-snippet) (per-graph `auth_level` snippet) |
| `streaming_authorization/` | [`true_streaming_agent`](true_streaming_agent/README.md#authorization-hook-authorize) |

## Conventions

Every graph-hosting example ships with:

- `README.md` — copy-pasteable `func start` + verification curl
- `function_app.py` — the LangGraph wiring
- `graph.py` — the compiled graph
- `host.json` — the standard Azure Functions host config
- `local.settings.json.example` — copy to `local.settings.json` before running
- `requirements.txt` — pinned to a tested package version range

Utility examples (e.g. `maintenance_timer`) may omit `graph.py` when they do not host a graph.

### Dependency target and clean-install certification

The four primary learning-path examples and the default-path `simple_agent` (the example the
5-minute tutorial installs) intentionally target the published
`azure-functions-langgraph>=0.14.2,<0.15` line in their checked-in requirements.
They are onboarding artifacts that a newcomer can install from PyPI; they do not
claim to install unreleased behavior from development `main`. Release Please
does not manage these example bounds, so changing that published target is an
explicit compatibility decision rather than part of a source version bump.

CI certifies both perspectives separately on Python 3.11:

- **Published onboarding:** installs each `requirements.txt` unchanged in a fresh
  environment and runs dependency, fake-route, and mocked real-model checks.
- **Candidate wheel:** preserves the same example dependencies while replacing
  only the adapter requirement with the wheel built from the current checkout;
  it asserts the adapter import comes from that installed wheel, not `src/`.

See [`docs/testing.md`](../docs/testing.md#example-verification-levels) for how
these lanes differ from import smoke, real Functions host smoke, and release
cloud certification.

The checker also includes both pinned official examples. Their requirements
target exactly published **0.14.2**, independently of the four-example learning
path range above. Add `--local-host` for the opt-in Core Tools/Azurite check;
see the [official memory example](official_langgraph_conversation/) for exact
ports, baseline substitutions and recorded local scope. This adds no Azure CI
step or release gate; the manual Azure runs recorded in the two example READMEs
are one-off evidence, not release certification.

## Representative official scenarios

[`official_langgraph_cases.json`](official_langgraph_cases.json) selects seven
official Python scenarios, not a universal coverage inventory. Schema version 1
is enforced by `tools/official_example_manifest.py` and its negative tests in
`make test`; run `make validate-official-examples` to check the file alone.
Validation checks structure, pinned URL/revision consistency and evidence presence,
not upstream availability, license interpretation or behavioral parity.

The same manifest separately records optional LangChain `create_agent` and
Deep Agents `create_deep_agent` no-context adoption probes under `adoption_cases`.
The [LangChain record](../docs/testing.md#langchain-create-agent-no-context-adoption-probe)
documents its deterministic substituted model, installed-wheel handler/local-host
evidence, isolated current/minimum LangGraph versions and limits.
The [Deep Agents record](../docs/testing.md#deep-agents-research-adoption-probe)
documents its deterministic model/search substitutions, installed-wheel handler/local-host
evidence, current-only execution and minimum-version boundary.
It does not expand the seven-case aggregate or CI parity gate roster, replace the
tool-calling example's OpenAPI coverage, or make LangChain mandatory for end users.

Each case records immutable source and license links, runnable snippet assembly,
dependencies, model/backend, input, expected behavior, evidence, limitations and
the follow-up issues that own native-versus-hosted comparison. Preserve the MIT
notice when assembling source. Dependency names are assembly requirements, not
newly certified locks; a future execution must retain its exact resolved inventory.

Evidence statuses mean: `unverified` (selected, not executed), `baseline-only`
(native only), `local-host verified` (real Core Tools), `Azure verified`
(scoped live deployment), `substituted-partial` (changed model/backend or execution
contract), `blocked` (a named prerequisite prevents execution), and `unsupported`
(a demonstrated unsupported contract). Execution claims require evidence references.
Historical evidence applies only to its recorded date, versions and transport,
never automatically to the current wheel. No new cloud or provider run is claimed.

The existing runner consumes this manifest with `--parity`, currently wiring the
basic case and a separately labeled fake-model Quickstart calculator. See the
[local parity commands and remaining cases](../docs/testing.md#shared-official-example-parity-local-only).
The manifest's `runner` text records its selection-time baseline and extensions under the
[shared comparison runner issue](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1111).
`make certify-examples-published` already includes the basic case and the existing
fake/Blob conversation substitution; `make certify-examples-candidate WHEEL=<wheel>`
does the same with a wheel from `make build`. For the existing opt-in host command,
ports and cleanup, follow the [conversation README](official_langgraph_conversation/README.md#repeatable-published-wheel-and-candidate-check).
Those checks do not establish original Anthropic/Postgres parity. In parity mode,
`--examples` accepts `official_langgraph_basic` and `official_langgraph_calculator`,
not manifest ids. Other cases have explicit diagnostic selections described in
the testing guide. The deterministic `parallel-send` case has standalone
native/registered-handler tests for execution state, reducer membership and
causal ordering; see [parallel Send parity](../docs/testing.md#official-parallel-send-standalone-parity).
Select it with `--parity --examples official_langgraph_parallel`; the shared
certifier supports installed-handler and optional `--local-host` comparisons.
Candidate host evidence passed both LangGraph lanes; the CI handler roster now
includes it. See the testing guide for the exact versions and limits.
Azure is blocked in the new report, never executed.

## Picking an example

> **Learning path (focused samples, not a cumulative build):** `azure_openai_agent` (real model; its `conversation_agent` graph adds in-memory per-thread memory and its `tool_calling_agent` graph adds a tool loop, no checkpointer) → `production_persistent_agent` (single chat node with Azure Blob persistence, no tool loop). Each is a standalone app showing one capability; see the capabilities table in the [root README](../README.md#recommended-learning-path). Per-`thread_id` separation is not authenticated user ownership.
>
> **[Build your own agent](https://github.com/yeongseon/azure-functions-cookbook-python/blob/main/docs/patterns/ai-and-agents/personal-langgraph-agent.md):** an integrated model + tools + memory recipe ([`personal_langgraph_agent`](https://github.com/yeongseon/azure-functions-cookbook-python/tree/main/examples/ai-and-agents/personal_langgraph_agent)) lives in the cookbook, not here.

- **Just want it running (no LLM)?** → `simple_agent`
- **Want a real Azure OpenAI agent? (start here after Quick Start)** → `azure_openai_agent`
- **Want conversation memory (same `thread_id` continues a chat)?** → `azure_openai_agent` (`conversation_agent` graph)
- **Want a real production agent whose memory survives restarts and scale-out?** → `production_persistent_agent`
- **Want the agent to call tools (APIs, DBs, other Functions)?** → `azure_openai_agent` (`tool_calling_agent` graph)
- **Switching from LangGraph Cloud / using `langgraph-sdk`?** → `platform_compat_sdk`
- **Need state to survive restarts and scale-out, Managed Identity, Postgres, Cosmos DB or SQLite?** → [`production_persistent_agent` settings variants](production_persistent_agent/README.md#settings-variants)
- **Want OpenAPI / Swagger UI on a real agent?** → `azure_openai_agent` (bridge wired into its app); the bridge call is one line (`register_with_openapi(app)`), see [`azure_openai_agent`](azure_openai_agent/README.md#openapi--swagger-ui)
- **Mixing public and private graphs?** → the per-graph auth snippet in [`production_persistent_agent`](production_persistent_agent/README.md#per-graph-host-authorization-snippet)
- **Serving a graph with async nodes (`await` real I/O)?** → `versioned_output_agent` (`async_agent` graph)
- **Shipping run telemetry to Application Insights (KQL dashboards)?** → `observability_app_insights`
- **Recovering orphaned run locks automatically?** → `maintenance_timer`
- **Driving a graph from Service Bus messages (background jobs, decoupled pipelines)?** → `service_bus_agent`
- **Need true incremental token streaming (not buffered SSE)?** → `true_streaming_agent`
- **Need long-running async runs with a poll/cancel lifecycle (Durable Functions)?** → `durable_async_agent`
