# Production Guide

This guide focuses on production hardening for `azure-functions-langgraph` deployments on Azure Functions.

Start with the [core adapter model](architecture.md#core-state-and-thread-exclusion)
and [Quickstart](getting-started.md). Production is not synonymous with
distributed deployment: choose the extra infrastructure only when your topology
or delivery requirements need it. The [distributed deployment section](#distributed-deployment)
separates writer exclusion, Platform metadata, long-running execution and
message ordering; none replaces the others.

## Deploying first? Start elsewhere

This guide covers production decisions, not first deployment. To get a graph running on Azure, use [Choose a Plan](choose-a-plan.md) and [Deploy to Azure](deployment.md); the [Flex Blob reference](production-reference.md) is the verified storage-backed layout. Return here when you need a decision below. The process-local and non-fencing limits are stated once, in [Blob checkpointer single-writer assumption](#blob-checkpointer-single-writer-assumption); other sections link to it.

## Find your decision

Production work here is a set of independent decisions, not one checklist. Start with the row that matches your question; each link goes to the section that owns the answer.

| I need to decide... | Read |
| --- | --- |
| Who may call my graphs, and how do I authorize per user? | [Authentication & Authorization](#authentication-authorization), then [security](security.md) |
| How do I see runs, failures and health? | [Observability](#observability) |
| What happens when a request outlives the Functions timeout, or the client disconnects? | [Timeouts & Cancellation](#timeouts-cancellation) (start at [timeout limits](#azure-functions-timeout-limits)) |
| How do I run work longer than the timeout? (Experimental) | [Async runs via Durable Functions](#async-runs-via-durable-functions-experimental) |
| How do I cap request size, or what does streaming really do? | [Request & Input Limits](#request-input-limits), [Streaming Behavior](#streaming-behavior) |
| Do I need more than one instance, or shared writers? | [Choose by requirement, not by backend](#choose-by-requirement-not-by-backend), then [Distributed deployment](#distributed-deployment) |
| Where do I persist state (Blob, Table, Postgres) and for how long? | [Storage Configuration](#storage-configuration) |
| What is the Blob single-writer limit, and is a lease a fence? | [Blob checkpointer single-writer assumption](#blob-checkpointer-single-writer-assumption) |
| What can break when I upgrade or redeploy? | [Upgrade and deployment caveats](#upgrade-and-deployment-caveats) |

Nothing in this guide is a production certification; sections state the evidence and limits they rest on.

## Authentication & Authorization
### Default auth behavior

`LangGraphApp` defaults to function-key HTTP access:

```python
# src/azure_functions_langgraph/app.py
auth_level: func.AuthLevel = func.AuthLevel.FUNCTION
```

This default is intentionally secure: deploying a `LangGraphApp()` without any auth configuration will require a function key on every request.

If you opt into `ANONYMOUS` at the app level, the library emits an unconditional `UserWarning` at construction time (regardless of environment). This ensures the choice is always visible in test output, CI logs, and startup output.

```python
# Opting into anonymous access (e.g. local dev) emits UserWarning:
# UserWarning: LangGraphApp is using ANONYMOUS auth. ...
app = LangGraphApp(auth_level=func.AuthLevel.ANONYMOUS)
```

⚠️ `ANONYMOUS` is convenient for local development but too permissive for internet-facing production APIs.

### Set a production-safe app-level auth level

`FUNCTION` is the default (recommended baseline). Use `ADMIN` only for tightly controlled internal surfaces.

```python
import azure.functions as func

from azure_functions_langgraph import LangGraphApp

app = LangGraphApp()  # default: FUNCTION
app = LangGraphApp(auth_level=func.AuthLevel.ADMIN)  # only if truly internal
```

### Per-graph auth override

You can override auth for specific graphs via `register()`:

```python
import azure.functions as func

app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)

# Production default for private endpoints
app.register(graph=internal_graph, name="internal", auth_level=func.AuthLevel.FUNCTION)

# Explicitly public endpoint (only when intended)
app.register(graph=public_graph, name="public", auth_level=func.AuthLevel.ANONYMOUS)
```

Use per-graph overrides to keep a strict default while exposing narrowly scoped public routes.

⚠️ **Scope**: Per-graph `auth_level` overrides apply only to **native routes** (`/api/graphs/{name}/invoke`, `/api/graphs/{name}/stream`).
When `platform_compat=True` is enabled, all platform-compatible routes (`/api/threads/...`, `/api/runs/...`) use the **app-level** `auth_level` regardless of per-graph overrides. Because a stricter per-graph key would otherwise be bypassed through those shared routes, building an app with a graph *stricter* than the app-level `auth_level` while Platform or Durable routes are enabled raises `ValueError` (`mixed-auth` in the [topology table](#topology-validation-880)); looser graphs and native-only apps are unaffected.

### API Management integration pattern

For production, a common pattern is:

1. Set Function routes to `FUNCTION` auth.
2. Place Azure API Management (APIM) in front of the Function App.
3. Require client auth at APIM (JWT/OAuth2/subscription key/mTLS).
4. Keep Function keys private between APIM and Function App.
5. Apply APIM rate limits, IP filtering, and request validation policies.

This creates a layered security model: edge auth and governance in APIM, key-based gate at the Function layer.

- [Azure Functions authentication and authorization](https://learn.microsoft.com/en-us/azure/azure-functions/security-concepts)

## Observability
### Run telemetry with the built-in `RunObserver` (recommended)

The package emits **run-lifecycle domain signals** through a pluggable
[`RunObserver`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/src/azure_functions_langgraph/observability.py). Every native
invoke/stream run (and every Platform `runs/wait` / `runs/stream` run) notifies
the observer on `started`, `completed`, `failed`, and `rejected`, carrying an
immutable `RunContext` of **correlation identifiers and timing only** — never
input, output, config, headers, or secrets.

For zero-boilerplate telemetry, wire the built-in, dependency-free
`LoggingRunObserver`:

```python
import logging
from azure_functions_langgraph import LangGraphApp, LoggingRunObserver

logging.getLogger("azure_functions_langgraph.observability.run").setLevel(logging.INFO)

app = LangGraphApp(observer=LoggingRunObserver())
```

It emits one structured log record per lifecycle event under a single `extra`
key (`langgraph_run`) containing `graph_name`, `endpoint`, `run_id`,
`thread_id`, `assistant_id`, `stream_mode`, `transport`, `has_checkpointer`,
`invocation_id`, `lock_backend`, `trigger_type`, `duration_ms`, a derived `status`, and — on failure — the
exception `error_type` (class name only). Azure Functions' native Application
Insights integration surfaces these fields under `customDimensions`. See
[`examples/observability_app_insights/`](../examples/observability_app_insights/)
for a full KQL walkthrough (run count, latency percentiles, error rate, and
per-thread correlation).

**Boundary.** The package owns the *domain signal* only. It does **not** own log
formatting, App Insights ingestion, OpenTelemetry exporters, tracer-provider
setup, sampling policy, or PII redaction — those stay in your logging
configuration. Observer failures are isolated and can never fail a graph run.
To write your own observer instead, see
[`examples/observability_app_insights/`](../examples/observability_app_insights/#writing-your-own-observer).

### Custom logging integration

If you also instrument your own nodes, these practices pair well with the
observer above:

- Emit structured fields (`graph_name`, `thread_id`, `assistant_id`, `run_id`, `status_code`, `duration_ms`).
- Log explicit lifecycle markers: request received, graph started, graph completed/failed.
- Include error categories (`validation_error`, `execution_error`, `storage_error`) to simplify alerting.

[`azure-functions-logging-python`](https://github.com/yeongseon/azure-functions-logging-python) provides structured logging helpers that pair well with this package — use it to *route/format* the records the observer produces.

### Application Insights correlation

Azure Functions automatically wires requests/dependencies into Application Insights when enabled in the Function App.
Use this to correlate:

- incoming HTTP request
- graph invocation log records
- downstream dependency calls (LLM/API/storage)
- final success/error outcome

This enables end-to-end traceability for each run.

The identifiers are related but not interchangeable:

- **Functions invocation ID** identifies one Azure Functions worker invocation.
  It is not currently available to generated HTTP handlers: adding an optional
  `func.Context` parameter makes current Python workers reject the function at
  indexing time, while making it required would break direct/test invocation
  compatibility. `RunContext.invocation_id` therefore remains `None` for HTTP,
  and request payload fields can never set or override it.
- **Request/run ID** is this package's sanitized `X-Request-ID` value (or an
  generated opaque value). It is `RunContext.run_id` and correlates responses,
  SSE error metadata, and run-observer records.
- **W3C trace ID** comes from an ambient OpenTelemetry context established by
  operator-supplied Functions/OpenTelemetry instrumentation. The package does
  not parse `traceparent` or create that request context. When one is already
  active, `OTelRunObserver` explicitly preserves it so run and rejection spans
  are children of the active request span; without external instrumentation,
  they are root spans.
- **Application Insights `operation_Id`** is the backend representation of the
  W3C trace ID for correlated telemetry. It is not the Functions invocation ID
  or the request/run ID; query those separately as span attributes or custom
  dimensions when cross-checking a single invocation.

`StreamingLangGraphApp` likewise uses a FastAPI/ASGI extension contract that
exposes the ASGI request but not a `func.Context`. Request/run-ID and ambient
W3C trace correlation still works on both HTTP surfaces when instrumentation
has populated the ambient context.

### Health endpoint

`GET /health` (exposed as `GET /api/health` with the default Functions route
prefix) is a minimal **liveness probe** — it returns `{"status": "ok"}` and
nothing else, confirming only that the app process is up.

⚠️ This is a **liveness endpoint**, not a dependency-readiness check.
It does not probe Blob Storage, Table Storage, or downstream LLM availability.
For deep health checks, implement a custom endpoint or use Azure Monitor availability tests.

Configure `readiness_checks` to opt into `GET /api/health/ready` for dependency
traffic gating. The route is protected by the app auth level by default and can
use an independent `readiness_auth_level`. Callbacks may be synchronous or
asynchronous and must return a boolean. `readiness_timeout_seconds` (default
five seconds) is one **total deadline for the complete probe**, measured from
submitting the component checks until the response is assembled; it is not a
per-component timeout. It must be finite and greater than zero.

```python
app = LangGraphApp(
    readiness_checks={"table": check_table, "model": check_model},
    readiness_timeout_seconds=5,
)
```

Responses expose only component names with `ok` or `failed`: HTTP 200 means all
checks passed, while HTTP 503 means one failed, raised, or timed out. Exception
text, endpoints, and credentials are never returned. Prefer Azure Monitor or
provider-native monitoring when you need historical alerting, external network
vantage points, or detailed dependency diagnostics.

Readiness work is bounded per `LangGraphApp` instance by a dedicated executor
with at most four worker threads and at most one in-flight invocation per
component. If a synchronous callback exceeds the probe deadline, Python cannot
forcibly stop its thread; later probes report that component as failed and reuse
the same in-flight invocation instead of creating more workers. A finished
invocation is refreshed on the next probe. Consequently, a permanently hung
callback can occupy one of the four readiness workers until the host process
exits. Every operator-owned network callback must configure its own SDK timeout
shorter than the total probe deadline. Async callbacks are awaited, but should
also apply cancellation/timeouts to their dependency operations.

The liveness probe uses `health_auth_level`, which defaults to `ANONYMOUS`
independently of `auth_level` — so it stays reachable as an unauthenticated
probe even when the rest of the app requires a function key. It never
enumerates registered graphs.

### Health details endpoint

`GET /health/details` (exposed as `GET /api/health/details`) returns the
registered-graph inventory — graph names, descriptions, and checkpointer
status. Because that information is more sensitive than a liveness signal, it
uses `health_details_auth_level`, which defaults to the app-level `auth_level`
(`FUNCTION`). The inventory is therefore **protected by default**; set
`health_details_auth_level=func.AuthLevel.ANONYMOUS` to expose it publicly.

```json
{
  "status": "ok",
  "graphs": [
    {
      "name": "my_agent",
      "description": "Customer support agent",
      "has_checkpointer": true
    }
  ]
}
```

Use this endpoint for liveness checks and deployment validation.

Monitor health check success rates, response-time percentiles (P50/P95/P99), and HTTP error rates by endpoint and graph name.

## Timeouts & Cancellation
### Azure Functions timeout limits

Execution timeout is governed by Azure Functions plan and `host.json`:

| Plan | Default timeout | Maximum timeout |
|------|-----------------|-----------------|
| Consumption | 5 minutes | 10 minutes |
| Flex Consumption | 30 minutes | Unlimited (configurable) |
| Premium | 30 minutes | Unlimited (configurable) |
| Dedicated (App Service) | 30 minutes | Unlimited |

### Runtime behavior in this package

Graph execution is synchronous from the HTTP handler perspective.
`graph.invoke()` and `graph.stream()` run until completion (or failure).

- No package-level timeout wrapper is applied around graph calls.
- No package-level timeout wrapper is applied around graph calls on the synchronous HTTP path. For a built-in async run lifecycle with a cancellation endpoint, see "Async runs via Durable Functions" below.

⚠️ If a graph exceeds platform timeout, the request fails at the Functions host boundary.

⚠️ **HTTP response ceiling**: Azure Functions enforces a hard **230-second** limit on HTTP response time regardless of `functionTimeout`.
Graph invocations that exceed 230 seconds will fail with a gateway timeout even if `functionTimeout` allows longer execution.
For workloads approaching this limit, consider async patterns (queue trigger + status polling) instead of synchronous HTTP.

### Async runs via Durable Functions (experimental)

For workloads that exceed the synchronous HTTP ceiling, opt into the built-in
Durable Functions-backed async run lifecycle with
`LangGraphApp(async_runs="durable")` (requires the `durable` extra). This adds a
create / poll / cancel control plane so callers no longer hold an HTTP
connection open for the duration of the run:

- `POST /api/graphs/{name}/runs` — start a run, returns `202` with a `run_id`
- `GET /api/runs/{run_id}` — poll normalized status
- `POST /api/runs/{run_id}/cancel` — request termination of a run (see
  [Cancellation](#cancellation-of-durable-runs) for what that does and does not mean)

The graph executes inside a Durable **activity**, never the orchestrator, so
replay determinism is preserved. Durable history is not a replacement for
LangGraph checkpoints. See the [support-scope decision](architecture.md#durable-support-scope-current-behavior-and-accepted-direction) and
[`examples/durable_async_agent/`](../examples/durable_async_agent/).

Durable removes the **HTTP request-response** ceiling, not the Function execution
timeout: the activity running the graph is subject to the same `functionTimeout`
as any other function (Consumption maximum 10 minutes; see
[timeout limits](#azure-functions-timeout-limits)), and a timeout is recorded as
a failed activity ([Azure docs](https://learn.microsoft.com/en-us/azure/azure-functions/durable-functions/durable-functions-perf-and-scale#function-timeouts)). A single
long graph run must still fit that limit.

This is an **execution and polling** choice, not a concurrency workaround.
Activities acquire the app's `ThreadLock` only for checkpointed graphs with a
thread ID. They do not acquire the Platform `ThreadStore` run lock. Multiple
orchestrations can target the same checkpoint, and at-least-once activity
delivery still requires idempotent side effects. Cancellation terminates the
orchestration; it does not forcibly stop an already-running activity or Python
worker thread. Bound tools and storage calls and apply the
[mixed-surface requirements](#interaction-with-platform-compatible-runs).

#### Submission identity and uncertain outcomes

An optional client-supplied `run_id` is the **orchestration identity** (the Durable
`instance_id`), not an idempotency key. Every create request submits to the backend;
the adapter does not deduplicate repeated submissions. Submitting the same ID again
can restart or replace a run according to backend behavior. The Python SDK's
[`start_new` contract](https://learn.microsoft.com/en-us/python/api/azure-functions-durable/azure.durable_functions.durableorchestrationclient#azure-durable-functions-durableorchestrationclient-start-new)
documents replacement of an existing instance.

If submission times out or its acceptance is uncertain, **poll or reconcile using
the known ID**, rather than blindly submitting it again. A transient `404` does not
prove that submission was rejected. Applications requiring retryable submission
must own their deduplication and reconciliation policy; a supplied ID alone gives
no exactly-once guarantee. This HTTP submission concern is separate from Activity
redelivery, orchestrator replay and idempotency of tool side effects described below.

#### Create and poll backend failures

If the backend raises during create, the response is a sanitized `502` with
`run_id` and `error.code: "submission_unknown"`. This is not a client validation
failure: acceptance may already have occurred. Poll or reconcile that ID before
resubmitting; the adapter makes no implicit retry. This applies to generated IDs
as well as supplied IDs. Repeated submission is not deduplicated.

A failed poll lookup returns a sanitized `502` with `run_id` and
`error.code: "status_unavailable"`, not a missing-run response. A successful lookup
of an unknown run still returns `404`; successful create and poll responses are
unchanged. Backend exceptions are logged server-side, not returned in either body.

#### Durable create request validation

Before scheduling, create requires `config` and `config.configurable` to be JSON
objects or null (omitted values remain supported; a null `configurable` is treated
as omitted when the Activity rehydrates the payload). The effective `thread_id` must
be a non-empty printable ASCII string of at most 256 characters, or null/omitted.
An explicit non-null `thread_id` takes precedence over
`config.configurable.thread_id`; only the selected ID is validated. Legacy scalar,
list and omitted `input`, null config and other config fields remain supported.

The app's `max_input_depth` and `max_input_nodes` apply separately to Durable
`input` and `config`, before submission. Invalid shapes or structural-limit
violations return a value-free `400 {"error": "..."}` without scheduling a run.
Oversized bodies still return `413`, before JSON parsing. These checks do not add
application authorization, submission deduplication or an Activity retry policy.

#### App-owned DFApp migration

**Optional migration design, following the support direction the maintainer accepted in
[#984](https://github.com/yeongseon/azure-functions-langgraph-python/issues/984).**
Existing `async_runs="durable"` callers can keep the current API; this is not a
removal notice or a requirement to migrate now. The proposed integrated example
belongs to [Cookbook issue #350](https://github.com/yeongseon/azure-functions-cookbook-python/issues/350).
The steps below describe application responsibilities, not a shipped replacement
or a drop-in wire-compatible sample.

The current built-in routes use the app-level host authentication and **do not
invoke `LangGraphApp(authorize=...)`**. Function keys are not principal-to-run
ownership. Do not expose the built-in routes to mutually untrusted principals
on the assumption that the native callback protects them. See the
[app-wide boundary and proposals](architecture.md#durable-support-scope-current-behavior-and-accepted-direction).

1. **Own the Functions entry point.** Create an application-owned
   `azure.durable_functions.DFApp(http_auth_level=func.AuthLevel.FUNCTION)` and
   register a fixed HTTP starter with `route` and
   `durable_client_input(client_name="client")`. Retain the same compiled graph
   and checkpointer configuration in application code. Do not import this
   package's private `durable/_*` handlers or assume that passing your `DFApp`
    into `LangGraphApp` is a supported composition API. Native classic HTTP now
    has the experimental [existing-app Blueprint export](usage.md#existing-app-composition-experimental):
    a separately configured native-only adapter exports `to_blueprint()`, and the
    parent app registers it once with `register_functions`. That export rejects
    `async_runs="durable"`, Platform and Service Bus registrations; it does not
    migrate built-in Durable lifecycle routes or their histories. Validate any
    app-owned `DFApp` composition and route/auth conflicts before deployment;
    the HTTP + timer example is not Durable-host certification. Keeping the
    native host separate remains an option; coordinate shared checkpoint writers
    in either topology.
2. **Authorize before submission.** In the starter, authenticate a verified
   principal, parse bounded input/config, allow-list graph selection and check
   graph entitlement plus thread ownership. Derive tenant/thread identity from
   protected application policy, not an asserted body field. Establish a
   durable application-owned binding of principal/tenant, run ID and thread
   before submitting. With the injected `DurableOrchestrationClient`, call
   `await client.start_new("app_graph_orchestrator", instance_id=run_id,
   client_input=payload)`. Use a fixed orchestrator name, not a caller-selected
   management target. Handle the crash/unknown-outcome window between ownership
   recording and submission with reconciliation, not blind duplicate creation.
3. **Keep graph work in Activities.** Register a deterministic generator with
   `orchestration_trigger(context_name="context")`; it reads `context.get_input()`
   and yields `context.call_activity("app_graph_activity", payload)`. Register
   the Activity with `activity_trigger(input_name="payload")`. Only the Activity
   resolves and invokes the existing graph using `graph.invoke(...)` or
   `await graph.ainvoke(...)`, with the authorized thread config. Keep network,
   tools, clocks and business side effects out of the replayed orchestrator.
4. **Own poll and cancel too.** Register app-owned routes that authenticate each
   request and verify its protected principal-to-run binding **before** calling
   `await client.get_status(run_id)` or
   `await client.terminate(run_id, reason)`. Scope result visibility, sanitize
   failures and keep reasons free of secrets. Decide a non-disclosing denial/
   not-found policy. Do not return privileged Durable management URLs/keys to
   callers as a shortcut around these checks; restrict direct backend and
   alternate management access. Native `authorize` does not run inside your
   Activity either: admission and any later revocation policy are app-owned.

Moving invocation into your Activity transfers adapter responsibilities; it
does not automatically retain the built-in lock, observer or result envelope:

| Concern | Application-owned responsibility |
| --- | --- |
| Ownership | Enforce graph/thread entitlement at create and run ownership at every poll/cancel; protect the ownership mapping, retention and tenant isolation. This guide ships no run registry. |
| Submission deduplication | Define tenant-scoped request keys, atomic claims, payload-conflict behavior and unknown-submission reconciliation. A chosen Durable instance ID or a check-then-start lookup is not an application-wide exactly-once protocol. Do not infer this guarantee from the built-in `run_id` field. |
| Side-effect deduplication | Assume Activity redelivery. Carry a stable logical-operation key to tools/providers that atomically enforce it, covering the post-effect/pre-checkpoint crash window. Checkpoints and orchestrator replay do not make tool effects exactly-once. |
| Bounded execution | Budget each Activity under plan/host execution limits; set independent LLM, tool, storage and retry budgets. Divide genuinely long workflows into bounded resumable operations, not a single unlimited graph call. A durable timer or orchestration termination does not abort an in-flight Activity. |
| Checkpoint recovery and exclusion | Preserve checkpoint storage/namespace, authorized thread identity and schema compatibility. Acquire/release the shared distributed lock for all writers and retain it until graph work actually quiesces. Define resume versus fresh-input behavior and lease-loss handling; direct graph invocation does not acquire the adapter's lock automatically. Blob leases/guards are not storage fencing. |
| Cancellation | Distinguish request acknowledgement, terminal orchestration status and actual worker quiescence. Add cooperative stop checks between bounded steps if needed; do not unlock or start conflicting recovery work merely because the orchestration is terminated. External effects need idempotency/compensation, not an assumed rollback. |
| Results and operations | Specify the app's status/output schema, redaction, telemetry, retention/purge and backend-error policy. Durable's raw status is not automatically the adapter's normalized envelope. Test deployment changes against in-flight histories. |

**Cut over without abandoning existing runs.** First validate app-owned create,
poll, cancel, cross-principal denial, duplicate submission, interrupted Activity
redelivery and checkpoint recovery with the actual graph. Give the new routes
and orchestration functions distinct names, and use an isolated task hub for a
separate host. Route only new submissions to the replacement. Keep old lifecycle
routes, credentials policy and compatible orchestrator/Activity code available
for outstanding old run IDs until their retention/drain policy permits removal;
do not rewrite their histories or repoint old IDs into a new task hub. Preserve
the mapping from run IDs to their owning host so poll/cancel still reach the
right backend. A rollback must stop new submissions to the new path without
resubmitting accepted work; neither terminal status nor elapsed drain time
alone proves old Activities have stopped writing shared checkpoints.

The API names above were checked against `azure-functions-durable` 1.7.0. They
are wiring fragments, not a deployable security implementation. Follow the
[Python v2 quickstart](https://learn.microsoft.com/en-us/azure/durable-task/durable-functions/quickstart-python-vscode),
[instance-management APIs](https://learn.microsoft.com/en-us/azure/durable-task/common/durable-task-instance-management)
and [orchestrator constraints](https://learn.microsoft.com/en-us/azure/durable-task/common/durable-task-code-constraints)
for SDK details. App-specific validation and bounded real-runtime evidence
remain necessary; the existing [#811](https://github.com/yeongseon/azure-functions-langgraph-python/issues/811)
work stays separate from release gates. The detailed cancellation and redelivery
boundaries below correspond to
[#809](https://github.com/yeongseon/azure-functions-langgraph-python/issues/809)
and [#810](https://github.com/yeongseon/azure-functions-langgraph-python/issues/810).

#### Cancellation of Durable runs

Durable termination is **asynchronous** and ends the *orchestration*. It does not
interrupt an Activity that is already running, so the graph and its tools can keep
executing, and writing checkpoints, after the cancel call returns and even after
`GET /api/runs/{run_id}` reports `cancelled`. The cancel endpoint therefore claims
only what it observed:

| Situation | Response | `terminate` called |
| --- | --- | --- |
| Unknown run | `404 {"run_id", "error": "run not found"}` | no |
| Run still in flight (pending, running, suspended) | `202 {"run_id", "status": "cancel_requested"}` | yes |
| Run already finished (success, error or cancelled) | `200 {"run_id", "status": <that status>}` | no |
| Status lookup or termination call failed | `502 {"run_id", "error": {"code": "cancel_failed", ...}}` | attempted if it got that far |

- `cancel_requested` means *the termination call returned without reporting a
  failure; termination and worker stoppage are not confirmed*. It is not a
  lifecycle status and `GET` never returns it. The run can still complete normally
  (the Durable client returns normally for HTTP 202 and 410 alike, so a request that
  reached the host just after the run ended is acknowledged like an accepted one), so
  **poll `GET` until the status is terminal** and read the outcome
  there: `cancelled` if the termination took effect, `success` or `error` if the
  run finished first. Repeating the request is safe: while the run is in flight it
  asks again, and once it is terminal it answers `200` without calling `terminate`.
- A `cancelled` status from `GET` means the **orchestration** is terminated. It is
  not proof that the Activity or its tools stopped, and Durable status cannot prove
  that no worker side effect remains.
- A `502` carries a generic message only; the backend error is logged. After a
  failed termination call the outcome is unknown: poll `GET`.
- Right after a create, a `404` from `GET` or cancel does not prove that the run was
  not created: the orchestration may not be visible yet. Retry a few times before
  treating it as unknown.
- **Thread ownership.** For a checkpointed graph with a thread ID the Activity holds
  the app's `ThreadLock` while its graph call runs, also after the orchestration was
  terminated and, for a synchronous graph, also if the host cancels the Activity's
  task (a synchronous call cannot be interrupted, so ownership is kept until it
  returns). A new run for the
  same thread is rejected until then (its Activity reports contention and `GET`
  shows `error`). This holds only within the supported ownership lifetime: a lock
  that is lost, for example a Blob lease that could not be renewed, is not a fence
  (see the [Blob guard](#opt-in-guard-for-blob-checkpoint-writes-790)).
- **Non-idempotent tools.** Cancellation cannot roll back external effects or stop a
  tool call that is in flight, and Activity delivery is at-least-once. Give
  side-effecting tools an idempotency key or deduplicate them in the application;
  do not use cancellation as a safeguard against a duplicate or unwanted effect.
- **Redelivery, replay and retries.** These are three different things. A *redelivery*
  re-runs the Activity (and so the whole graph) with the same `run_id` and payload; a
  checkpointer does not stop it, because the adapter always invokes with the payload
  input and nodes' external effects can repeat. *Orchestrator replay* re-drives
  only the deterministic orchestrator and does not re-run the Activity. An
  *application retry* is a new run with a new `run_id`. Use an idempotency key derived
  from the stable `run_id` with a provider that enforces it atomically, and put retries
  inside the tool call with that same key rather than relying on Durable to re-run the
  Activity (a re-run repeats the whole graph, not one tool); see
  [`examples/durable_async_agent/`](../examples/durable_async_agent/) and
  `tests/test_durable_replay_idempotency.py` for the pattern and its limits.
  Carry that key in a `config.configurable` entry that LangGraph does not reserve
  (for example `app_run_id`). **Do not use `run_id` there:** LangGraph reserves it. It
  copies `configurable.run_id` into checkpoint metadata, and a later invoke on the same
  thread with the same value is treated as a resume of that run, so the new input is
  ignored and the nodes do not run. The adapter itself never sets it; see
  [Troubleshooting](troubleshooting.md#a-second-durable-run-on-the-same-thread-skips-the-graph).
- **Errors in Durable history.** A failed Activity stores only the exception class name
  and the fixed message `The run failed.` in the orchestration output, which is what
  Durable history, the Task Hub storage and the Durable management endpoints expose.
  Exception text is never stored there (it can carry connection strings or tokens). The
  raw exception is logged server-side by the Activity (`logger.exception`, with `run_id`
  and graph name but no input, config or result), so read it in Application Insights or
  the host log. `GET /api/runs/{run_id}` returns `{"code": "run_failed", "message": "The
  run failed."}` in a fixed `output.error` envelope for every failed status,
  including opaque backend failures and rejected Activities. No backend output
  fields or diagnostics are copied into failed responses; successful outputs
  retain their existing shape. The graph `input` and `result` are still stored in history as
  application data and need the access controls described in
  [Security](security.md#shared-persistence-is-a-trust-boundary).

- **Migration.** Earlier releases answered `202 {"status": "cancelled"}` at once.
  A client that treated that body as final must now poll `GET` until the status is
  terminal, and one that accepted only `202` must also accept `200` (the run had
  already finished). The Durable lifecycle is experimental and may change between minor
  releases; this change is marked breaking so release notes flag it.

#### Activity observer terminal outcomes

For a registered graph, each Activity attempt emits exactly one terminal observer
event. Completion waits for graph execution, output serialization and the entire
lock lifecycle, including release. `started` is emitted only after admission to
execution, so acquisition failures and contention have no preceding `started`.

| Outcome | Observer events, in order | Activity outcome |
| --- | --- | --- |
| Graph succeeds and lock lifecycle succeeds | `started`, `completed` | Normalized success with serialized result |
| Graph, ownership check or serialization fails | `started`, `failed` | Sanitized failure for the original exception |
| Lock acquisition raises | `failed` | Sanitized failure for the acquisition exception; graph is not invoked |
| Lock release raises after graph success | `started`, `failed` | Sanitized failure for the release exception; graph output is withheld |
| Graph fails and release also raises | `started`, `failed` | Original graph failure is preserved; both exceptions are logged server-side |
| Lock contention (no token) | `rejected` (`lock_contention`) | Normalized rejection; graph is not invoked |
| Cancellation during acquisition | `failed` | Cancellation propagates; no normalized failure result |
| Cancellation during graph execution or release | `started`, `failed` | Cancellation propagates, including when graph cancellation is followed by a release exception |

Failure results retain only the exception class and `The run failed.`, as described
above. Observer failure callbacks receive the original exception server-side;
custom observers must apply their own redaction policy. An unregistered graph
returns a sanitized failure without observer events because no graph context was
resolved. These are **per-attempt** events, not an exactly-once delivery guarantee:
Activity redelivery can emit another lifecycle for the same `run_id`. A release
failure can occur after graph side effects; it neither rolls them back nor proves
the lock remains held. This adds no retries, lease fencing or forced cancellation.

#### Live Durable observations (2026-11-24, Y1 / Python 3.12)

**Scope and limits first.** This is bounded evidence, **not restart/recovery
certification**. Durable lifecycle remains **Experimental**. The dispatch-only
`e2e-azure-durable.yml` lane deployed a candidate wheel to one Linux Consumption
(Y1) app in `koreacentral`, using the Azure Storage task-hub provider, Blob
checkpoints and a Blob lease thread lock. Both Azure artifacts report Python
3.12.16, `azure-functions` 1.26.0, `azure-functions-durable` 1.7.0 and
`azure-functions-langgraph` 0.14.2. The extension bundle range is `[4.*, 5.0.0)`;
its resolved extension version was not captured. No scale-out topology was
deliberately exercised, and one app is not proof of one worker process.

**All live runs.** Each linked run uploads `azure-durable-evidence` containing
`evidence.json` and JUnit results. Read the failed run as well as the passing one:

| Run / candidate | Observed result and interpretation |
| --- | --- |
| [45424662376](https://github.com/yeongseon/azure-functions-langgraph-python/actions/runs/45424662376), `main` at `f13ad5d` | 5 tests passed, zero skipped; deploy/test and cleanup jobs succeeded. Success: one attempt and one node entry, `pending → running → success`. Failure reporting passed with the sanitized public error. Same-thread second run: `rejected`, one attempt. |
| Same run, cancellation, 60 s hold | `cancelled_after_seconds=1.0`, `activity_completed_after_terminate=false`, `hold_finished=0`, `effects_applied=0`, `node_entries=1`, `attempts=1`, after observing for hold + 90 s. **No completion was observed within the bound**; this does not establish worker abort or its cause. |
| Same run, `az functionapp restart`, 90 s hold | **D — inconclusive interruption evidence.** Status `running → success`; attempts/started/completions all 1, effect calls/applied both 1, one VM-instance tag; test 108.575 s. `WEBSITE_INSTANCE_ID` identifies a VM, not a process. Same-process completion after a graceful drain/no-op is consistent with this record; recovery from interruption is not demonstrated. |
| [45429722085](https://github.com/yeongseon/azure-functions-langgraph-python/actions/runs/45429722085), probe candidate `7b362c6` | **Failed: 3 passed, 3 failed, zero skipped.** Login, provisioning, Core Tools, wheel build, publish and artifact upload succeeded. Success had one attempt/node entry (first observed status already `success`); failure reporting and contention (`rejected`, one attempt) passed. Cancellation observation raised an HTTP read timeout; no final cancel evidence was written. Both restart variants failed before control commands: restart while reading in-flight evidence, stop/start while creating its run. **D for both modes: neither interruption was exercised.** Cleanup deleted its resource group and verified removal. Precise timeout cause remains unproven; see the diagnosis below. |
| [45436237291](https://github.com/yeongseon/azure-functions-langgraph-python/actions/runs/45436237291), corrected probe `c56ced1` | **6 passed, zero skipped; every deploy/test/upload/cleanup step succeeded.** Success `pending → running → success`, one attempt/node entry; failure sanitized; contention second run rejected once. Cancellation, now last, reached `cancelled` in 0.8 s; its Activity subsequently completed (`hold_finished=1`, `effects_applied=1`, one attempt/node entry). |
| Same corrected run, restart, 240 s hold | **B — interrupted attempt redelivered on another process.** Attempts/started 2, completions 1, rejections 0, node entries 2, hold-finished 1. Initial process had no completion; different-process attempt at +339.714 s, hold finished +580.406 s, completion +580.735 s; terminal `success` at +583.186 s. Effect calls/applied 1/1. Restart returned at +3.952 s. |
| Same corrected run, stop/start, 240 s hold | **B.** Stop returned +2.960 s; `Stopped` observed +5.480 s; start returned +6.533 s. Attempts/started 2, completions 1, rejections 0, node entries 2, hold-finished 1. Different-process redelivery +392.606 s, hold finished +633.177 s, completion +633.501 s; terminal `success` +635.805 s. Effect calls/applied 1/1. |

**Timeout diagnosis and probe correction.** The failed run's first timeout was
during cancellation's unchanged 60 s hold, before any 240 s restart Activity was
created. Contention's 45 s first run had already reached success. Thus the retained
data does not support several long restart holds starving HTTP workers as the
initial cause. An owned local Core Tools 4.8.0 / Azurite 3.35.0 rehearsal with
three overlapping 60 s holds (one cancelled orchestration) kept health/evidence
requests responsive: maximum 0.368 s. This is not a Y1 CPU/worker reproduction.

A fake-storage call-count experiment did prove an introduced instrumentation
defect: the paired-marker endpoint constructed 23 container clients (each attempting
container creation), listed 16 times and downloaded 14 marker bodies for a
representative snapshot. The corrected endpoint uses one closed client, one listing
and one download per matching marker, deriving counts and paired timestamps from
those same reads. The regression test enforces that bound. Cancellation runs last
because a terminal orchestration is not proof its Activity stopped, and the lane
stops on its first failed scenario to avoid cascading observations. No thread-pool
setting or HTTP timeout was increased. A local host repeat passed before dispatch.
The passing Azure run shows this probe completes; it does **not** isolate which
change or transient host/storage condition caused the earlier timeout.

[Python concurrency guidance](https://learn.microsoft.com/en-us/azure/azure-functions/python-scale-performance-reference)
distinguishes sync worker-pool invocations from event-loop coroutines;
[`PYTHON_THREADPOOL_THREAD_COUNT`](https://learn.microsoft.com/en-us/azure/azure-functions/functions-app-settings#python_threadpool_thread_count)
defaults to `None` for Python 3.9+. The package offloads synchronous graph execution;
do not equate that executor with the worker's sync-invocation pool without measuring.
[Durable concurrency limits](https://learn.microsoft.com/en-us/azure/durable-task/durable-functions/durable-functions-perf-and-scale#concurrency-throttles)
bound loaded Activities, not proof of actual simultaneous sleeping threads.

**Probe settings and interpretation.** The strengthened fixture emits 16-hex
salted process tags derived from PID and Linux `/proc/self/stat` field 22 (start
ticks), also scoped by VM identity; raw values and the salt are not exposed.
Timestamp/tag pairs at Activity start, hold start/finish and Activity completion
separate deliveries from node entries. The harness records command timing,
timestamped status samples relative to the control command, attempts and process
tags, effect calls versus effects applied, and time to terminal status. Management
command output is not evidence that a worker was interrupted.

The requested modes are `az functionapp restart` and `stop → show state=Stopped
→ start`, targeting only the dispatch's own app. Each uses a 240 s hold: with a
fresh hold observation (at most 30 s old), a 90 s control-command cap and a 90 s
stop-state poll bound, stopping should precede natural hold completion; actual
markers, not that timing budget, determine the finding. The hold stays below the
unchanged default Consumption function timeout. Terminal observation allows
1,200 s from the first control command, within the unchanged 90-minute job limit.
The Azure Storage provider's
[`workItemQueueVisibilityTimeout` defaults to five minutes](https://learn.microsoft.com/en-us/azure/durable-task/durable-functions/durable-functions-host-json-settings),
and [Activity message visibility is renewed while the host is healthy](https://learn.microsoft.com/en-us/azure/durable-task/durable-functions/durable-functions-bindings#trigger-behavior).
Recovery after a killed worker can therefore take minutes, plus another hold and
cold-start/polling delays; it must not be inferred from a short wait.

Classification is **A** when one started Activity completes in that same process
(restart did not interrupt it); **B** when a previously unfinished attempt is
redelivered and completes in a different process, with the idempotent effect
applied once; **C** when no completion or terminal status appears within the
bound (stuck observation, not independent proof of a kill); **D** for other or
insufficient evidence. A failed bound remains a failing test, not permission to
weaken the terminal-status requirement. Classification is recorded, not asserted
as a package promise. Terminal normalized status, no duplicate applied effect
and no raw exception-text exposure are the restart outcome assertions; failed
control commands and unconfirmed stop state also fail probe integrity checks.

**Cancellation promise comparison.** The absence of a completion marker in the
passing Azure run differs from the
[2026-11-19 local Azurite rehearsal](https://github.com/yeongseon/azure-functions-langgraph-python/issues/811#issuecomment-7012783127),
which reported continued Activity completion and an effect after cancellation.
The Azure record is **consistent** with the acknowledgement/status warning above:
neither `cancel_requested` nor `cancelled` proves tool or worker stoppage. It does
**not cover** the categorical “does not interrupt” wording, continued checkpoint
writes, lock retention, or an already-in-flight external tool call. No statement
is conclusively contradicted by missing markers alone, so existing cancellation
promises were not changed on that basis. Do not turn either observation into a
guarantee of automatic abort or guaranteed continued execution. The corrected Azure
run directly observed completion and one applied effect after orchestration
cancellation, **consistent** with the warning that Activity work can continue.
Lock retention and an external tool already in flight remain **not covered**.

**What remains unproven.** One corrected Azure run observed interrupted-Activity
redelivery/recovery in both modes, and one targeted atomic-effect-blob run on one
deployment shape demonstrated post-effect duplicate suppression, but these runs do
not establish repeatability or direct owner-token handoff evidence, are not
repeatable coverage of all crash windows, are not exactly-once for external effects,
and do not establish universal checkpoint fencing. Premium/Flex, other Python/SDK lines,
other task-hub providers, multi-instance scale-out, sustained load, deployment
changes, long-running workflow compatibility and cross-region recovery are not
covered. These are in-region, point-in-time observations only. Keep
[#811](https://github.com/yeongseon/azure-functions-langgraph-python/issues/811)
open; the native release gate is unchanged.

#### Post-effect interruption observation (2026-11-28, Y1 / Python 3.12)

This follow-up for [#811](https://github.com/yeongseon/azure-functions-langgraph-python/issues/811)
targets only the missing **effect committed, node result not yet checkpointed**
window. It does not repeat the lifecycle, contention or termination scenarios
already evidenced above. It uses the existing `examples/e2e_durable_app` and
`infra/main.bicep`, with an opt-in 240 s hold inside the effect node **after**
the atomic create-if-absent effect blob succeeds and **before** the node returns.
The duplicate call skips that hold when the effect key already exists.

| Environment / artifact | Recorded value |
| --- | --- |
| Hosting | One temporary Linux Consumption Y1 app, `koreacentral`, Functions v4; Azure Storage task hub, Standard_LRS storage, Blob checkpoints and Blob lease thread lock; Application Insights disabled |
| Candidate | `origin/main` at `9417b9ba8170be59664894c3165a6af07983209d`, package `0.14.2`, built with `uv build --wheel`; bundled local wheel installed by remote Oryx build, not PyPI or editable source |
| Wheel SHA-256 | `fca98285bc97dd2929674e329f3343ba8eb3404a4512eceb2ab433102dd98be3` |
| Deployed versions | Python `3.12.16`, `azure-functions` `1.26.0`, `azure-functions-durable` `1.7.0`; publish output resolves LangGraph `1.2.24`, langchain-core `1.8.5`, azure-storage-blob `12.31.1` |
| Tools | Azure CLI `2.83.0`, Core Tools `4.8.0`, Bicep `0.41.2`, uv `0.11.7`; remote Oryx `0.2.20261027.2` |
| Extension | Bundle range `[4.*, 5.0.0)`; resolved Durable extension version **not captured** |

**Observed, not assumed:** before `az functionapp restart`, the run was `running`,
one Activity/node entry and one applied effect were visible, and no Activity
completion existed. Restart returned successfully in 1.123 s. The final record
has two Activity attempts, two graph node entries, two effect calls, zero
rejections, **one applied effect** and one completion, from the second salted
process tag only (`f9d97278f66ef6ca` → `ee86de5e16e4c906`). The second Activity
started 414.420 s after the first, then completed 0.925 s later; the runner
observed `running → success` 418.713 s after issuing restart. Its successful
result had `effect_applied=false`: the second call found the already committed
key. The optional test passed (one test, zero skips, 427.68 s including preflight),
and the strict JUnit validator accepted it. Classification **B** is supported by
the paired process/completion markers, not just the management command's exit code.
The [sanitized evidence record](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/e2e_durable_app/evidence-2026-11-28.json)
preserves those counts, timestamps, salted tags and cleanup results.

This demonstrates application-level duplicate suppression in one interrupted
Activity on real Azure. The graph re-executed despite its Blob checkpoints;
checkpoint persistence did not deduplicate fresh Activity input. The substitute's
atomic effect blob represents both the claim and the effect: it does **not** prove
that separately claiming a key and then calling an external payment/tool API is
atomic. See [#810](https://github.com/yeongseon/azure-functions-langgraph-python/issues/810)
for the local redelivery/idempotency contract. No exactly-once, automatic Activity
abort, fencing, latency SLO or unlimited-duration claim follows from this run.

**Ownership limitation:** the existing fixture exposes attempt/rejection markers,
not owner tokens. Its checkpoint guard is not enabled. Earlier same-thread
contention plus this second admitted attempt are indirect exclusion/reacquisition
observations, **not direct owner-token handoff, stale-release or fencing proof**.
No owner token was logged or exposed. That acceptance item remains incomplete;
#811 stays open. Other SDK/Python lines, Flex/Premium, scale-out, alternative
backends, deployment upgrades, cross-region and long-running workflows remain
uncertified by this experiment.

**Cleanup preceded this documentation:** the owned resource group was deleted
synchronously immediately after evidence/JUnit capture. Verification returned
`az group exists=false`, `az resource list --tag purpose=811-verify=[]`, and
`az group list` filtered for `DefaultResourceGroup-*` returned `[]`. No Entra
objects or role assignments were created. The local cleanup script's text diff
reported an empty-file versus blank-line mismatch; a subsequent JSON query
confirmed the default-group list was empty. This was a cleanup-report formatting
failure, not a retained Azure resource. The reproduction settings are in the
[fixture README](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/e2e_durable_app/README.md#post-effect-restart-probe).

### Configure timeout explicitly

Set `functionTimeout` in `host.json` to a value aligned with your plan and workload SLO.

```json
{
  "version": "2.0",
  "functionTimeout": "00:10:00",
  "logging": {
    "applicationInsights": {
      "samplingSettings": {
        "isEnabled": true,
        "excludedTypes": "Request"
      }
    }
  }
}
```

Production guidance:

1. Keep graph completion comfortably under timeout limits.
2. Cap upstream LLM/tool call timeouts so they fail fast.
3. Break long workflows into resumable steps via checkpointers.
4. Route very long orchestration to Durable Functions patterns when needed.

## Request & Input Limits

`LangGraphApp` enforces the following defaults to protect against oversized or deeply nested payloads:

| Limit | Default | Config parameter |
|-------|---------|------------------|
| Request body size | 1 MiB | `max_request_body_bytes` |
| Stream response size | 1 MiB | `max_stream_response_bytes` |
| Input JSON depth | 32 levels | `max_input_depth` |
| Input JSON nodes | 10,000 | `max_input_nodes` |

Override these in `LangGraphApp` constructor if your workload requires larger payloads:

```python
app = LangGraphApp(
    max_request_body_bytes=2 * 1024 * 1024,  # 2 MiB
    max_stream_response_bytes=4 * 1024 * 1024,  # 4 MiB
)
```

Requests exceeding these limits are rejected before graph execution begins.

## Streaming Behavior
### Current behavior (critical)

Endpoints registered by the classic `LangGraphApp` with `stream` in the path and
`Content-Type: text/event-stream` return SSE-formatted payloads, but the adapter
buffers them until graph execution completes.

This affects native and platform routes such as:

- `POST /api/graphs/{name}/stream`
- `POST /api/threads/{thread_id}/runs/stream`
- `POST /api/runs/stream`

⚠️ Clients receive the complete SSE body at once, not incremental chunks.

⚠️ **Buffered SSE response limit**: Stream responses are capped at **1 MiB** (`max_stream_response_bytes=1_048_576` by default).
If the accumulated SSE payload exceeds this limit, an `event: error` is injected into the SSE body rather than an HTTP 413/500.
Adjust `max_stream_response_bytes` in `LangGraphApp` if your graph produces large streaming output.

### Why this happens

This is a deliberate constraint of the classic `HttpRequest`/`HttpResponse`
adapter, which returns one fully formed response body; it is not a general Azure
Functions worker limitation. For true incremental delivery, use the separate
`StreamingLangGraphApp`, which uses the app-wide FastAPI/ASGI transport available
with Azure Functions runtime 4.34.1+.

> For how the Azure Functions Python worker loads and binds handlers, see the toolkit's
> [how the worker binds handlers](https://yeongseon.dev/azure-functions-python/platform/how-the-worker-binds-handlers/) reference — how invocation_id / handler binding works.

### Operational recommendation

For long-running production runs, prefer:

- `POST /api/threads/{thread_id}/runs/wait`
- `POST /api/runs/wait`

over the corresponding `/stream` routes to avoid UX and latency expectation mismatch.

⚠️ **Note**: Thread and run routes (`/api/threads/...`, `/api/runs/...`) are only available when `platform_compat=True` is set in `LangGraphApp`.

### True-stream cancellation and lock ownership

Configure `StreamingLangGraphApp(authorize=policy)` to check a verified ASGI
principal, graph entitlement and thread ownership on every native invoke/stream
request. Function keys grant app access, not resource ownership; the default
`authorize=None` remains permissive. The callback uses the typed
`StreamingAuthorizationContext`, not the classic `HttpRequest` context. See
[the security contract and adoption example](security.md#true-stream-authorization).
Sync callbacks must be nonblocking; use bounded async I/O for external policy
storage. Validation runs first, then authorization once before any graph or
checkpoint I/O, lock acquisition, or deferred response construction. Denials are
sanitized JSON 401/403/500, not SSE frames, and omit thread IDs from observer
rejection metadata. No API migration is required unless adopting the opt-in.

Authorization is admission-only: recheck current credentials on subsequent
requests/reconnects. An already-admitted response is not reauthorized when its
body executes, and an already-running stream is not revoked mid-flight.

`StreamingLangGraphApp` treats HTTP response lifetime and graph execution
lifetime as separate concerns. A disconnect cancels response production, but a
synchronous `graph.stream()` may already be running `next()` in a worker thread;
Python cannot terminate that thread safely.

Constructing a stream response does not acquire a lock, start a graph iterator,
or open an observer span. Ownership begins when the ASGI transport executes the
response (or a caller explicitly consumes its body). Acquisition still precedes
response headers, so contention returns JSON HTTP 409 rather than an SSE error
inside HTTP 200. The transport closes the prepared iterator even when header
delivery fails before the first body pull. An abandoned, never-executed response
therefore has no active token or span needing asynchronous finalization.

The adapter therefore retains the thread-lock token until the single in-flight
`next()` finishes, closes the iterator only after that worker has quiesced,
releases the token exactly once, emits one failed observer outcome, and then
propagates cancellation. This ordering applies before the first frame, between
frames, during frame production, and when the response iterator is explicitly
closed. Success emits `completed`; graph errors and the event cap emit an SSE
error plus `end` and report `failed`.

Each synchronous stream tracks at most one worker at a time—disconnects do not
spawn replacement workers. The trade-off is deliberate: if user code blocks
forever, cleanup and lock release also wait forever. This is not thread
termination or exactly-once business-side-effect protection. Bound every
synchronous LLM, tool, and storage operation with its own timeout, and account
for worker-process termination and distributed lease-loss behavior separately.
If a custom synchronous iterator raises a `BaseException` such as
`GeneratorExit` from `next()`, the worker transports it as an ordinary outcome:
the iterator is closed once, the lock is released only after that close finishes
(or fails), and the exception is then re-raised to the consumer. The exception
text is not sanitized for secrets, and exception chains are not guaranteed
secret-free.
Async graphs use native async-generator cancellation and cleanup; they do not
cross the synchronous iterator bridge.

## Distributed deployment

### Choose by requirement, not by backend

| Requirement | Start with | Boundary |
| --- | --- | --- |
| Native HTTP in one Python process | `LangGraphApp`, a checkpointer when state is needed, default `InProcessThreadLock` | Single-process exclusion only; one Azure instance is not necessarily one process |
| Shared checkpoint writers across processes/hosts | A distributed `ThreadLock`; `AzureBlobLeaseThreadLock` is the shipped low-cost Blob-backed choice | Requires shared lock keys/storage and lease-loss/recovery planning; custom backends remain supported |
| Platform thread CRUD, metadata and run status | Opt-in `platform_compat=True` plus a distributed `ThreadStore`, such as `AzureTableThreadStore` | Table run-lock CAS is additional to, not a substitute for, mixed-surface exclusion |
| Long execution without holding an HTTP connection | Opt-in Durable create/poll/cancel lifecycle | Not global serialization or exactly-once execution |
| Queued delivery and per-session message ordering | Service Bus; sessions only when explicitly configured | Scoped to one queue/subscription, not cross-route exclusion |

There is no automatic backend selection. Set the scale-out guards below to
catch accidental local defaults. Keep checkpoint storage, Platform metadata
and lock storage conceptually separate even when they share an Azure account.
Thread locking remains **Beta**; Durable and Service Bus remain **Experimental**.

<a id="concurrency--scale"></a>

### Thread-assistant binding and TOCTOU race

Platform runs bind a thread to its first assistant while acquiring the store's
run lock. `AzureTableThreadStore` uses ETag CAS for this transition; a conflicting
assistant is rejected rather than silently overwriting the binding. A custom
`ThreadStore` must preserve its atomic acquisition contract. This does not
coordinate native or trigger writers, which do not use the Platform store.

### Blob checkpointer single-writer assumption

Pending writes are replayed in `(task_path, task_id, write_index)` order on
both synchronous and native async Blob reads. Legacy write blobs without
`task_path` metadata use the empty path, preserving their task-ID/index order;
new writes already persist URL-encoded task paths. This ordering does not
provide concurrent-writer exclusion.

`AzureBlobCheckpointSaver` is designed around single-writer-per-thread semantics.
**One writer per thread is enforced by the thread lock**, not by the hint protocol. Use a shared
lock backend for shared storage writers, including direct saver calls and maintenance writes.
Concurrent-writer conflict resolution remains a non-goal.

The saver conditionally writes `latest.json` using ETags from the hint GET and dirty PUT responses.
Detected overlap raises `BlobCheckpointConflictError`; a final-publication conflict can happen
**after the checkpoint committed**. The saver attempts a conditional invalidation to make readers
scan, but that cleanup can itself fail. Stop and drain overlapping writers, including retries and
maintenance activity, before inspecting `list` and explicit checkpoint IDs. This detector adds no requests on
the normal single-writer path and does not fence checkpoint writes after lease loss.

A dirty hint left by a crashed single writer is not permanent: the next lock-holding writer scans
committed checkpoints and publishes a clean maximum-ID hint, restoring fast reads. Failed cleanup
under overlapping writers can instead leave a stale **clean** hint. Restoring the shared lock alone
does not repair it: subsequent reads and writes can still trust it. The
[offline legacy-writer recovery procedure](blob-checkpoint-format.md#offline-recovery-of-a-stale-clean-hint)
from #991 / #1024 verifies visibility recovery over legacy fixtures under quiescence, and explicitly
excludes concurrent-writer repair. It is not verified recovery for failed post-commit invalidation
under overlapping writers, even after they stop. That case remains outside the supported contract
and needs incident-specific investigation and validation before resuming under shared exclusion,
not a blind retry. See [conditional hint publication and its recovery limits](blob-checkpoint-format.md#conditional-hint-publication-and-recovery).

⚠️ **Operator impact**: Concurrent writes to the same thread/checkpoint namespace from multiple instances can produce inconsistent checkpoint state.
If your deployment runs multiple Function App instances, ensure each thread's writes are serialized (see Recommended production pattern below).

### Azure Table thread store scale envelope

`AzureTableThreadStore` uses a single partition key (`PartitionKey="thread"`) with client-side metadata filtering.
This is a design-envelope approximation, not an enforced limit, and generally works well up to roughly 100K threads (~500 entities/sec throughput).

Beyond that envelope, consider a sharded or higher-scale backend such as Cosmos DB.

#### Opt-in status index (experimental)

If `search(status="idle" | "interrupted" | "error")` without a metadata filter is the slow path, the
store can serve it from per-status, time-ordered hint rows (`AzureTableThreadStore(status_index=True)`).
It is off by default and does not change `count()`, unfiltered search or metadata filters. The full
contract is in the [adapter reference](adapter-reference.md#table-status-index-opt-in-experimental); the
operational points are:

- **Costs:** one extra write when a thread is created or newly enters a terminal status (a run goes
  from 2 to 3 writes), plus verification reads on search. Offsets above `status_index_offset_cap`
  (default 200) scan.
- **Roll out in order:** every instance index-aware (`status_index=True`), then
  `rebuild_status_index()`, then `audit_status_index(mark_ready=True)`. Readers scan until the marker is `ready`.
- **Mixed fleets are the hazard.** An instance without the option that creates or re-statuses a
  thread after the backfill leaves it without a hint, and indexed searches omit it until the next
  rebuild. Never run old and new writers together after `ready`; schedule `audit_status_index()`
  (it lists `missing` threads) and `repair_status_index()` from a Timer Trigger.
- **Roll back:** `disable_status_index()` first (readers scan after the cache TTL, default 30 s),
  then switch the option off, then optionally `disable_status_index(delete_rows=True)`. Re-enable
  only with a new backfill and clean audit.
- **Measured scope:** the [2026-11-24 real-Azure run](adapter-reference.md#real-azure-status-index-evidence-2026-11-24-801)
  records read/write amplification and latency at 1K, 10K and 100K threads. Latency is from a local
  workstation, not in-region; small pages benefited, but `limit=1000` was slower at every size.
  In-region latency, hot-partition throughput, sustained independent-process writers and scale
  repair/marker propagation remain unproven. The feature stays Experimental and default-off.

### Concurrency controls

Only `multitask_strategy="reject"` is supported.
Concurrent run submissions for the same thread are rejected with HTTP 409 — no queuing or interruption is implemented.

**Operator impact**: If your workload has bursts of concurrent requests targeting the same thread,
implement client-side retry with backoff, or use the queue-based worker pattern below.

#### Thread lifecycle (state machine)

```mermaid
stateDiagram-v2
    [*] --> idle: thread created
    idle --> busy: try_acquire_run_lock (ETag CAS)
    busy --> idle: run succeeds (release_run_lock)
    busy --> error: run raises / stream overflow
    error --> idle: next successful run
    busy --> idle: reset_stale_locks (older_than_seconds)
    idle --> [*]: thread deleted
```

A Platform-compatible thread holds at most one in-flight run. Acquisition is an
atomic ETag compare-and-swap; a concurrent attempt returns **409**. Release is
best-effort, so a host terminated mid-run leaves the thread `busy` until
`reset_stale_locks(older_than_seconds=...)` reclaims it. This is **not** an
automatic background task — you must invoke it periodically yourself (e.g. from a
Timer-triggered function or cron); set the threshold comfortably above your longest
expected run.

### Service Bus sessions and mixed surfaces

`register_service_bus(..., session=True)` opts into session-aware binding and
derives checkpoint `thread_id` from `msg.session_id`. A supplied
`thread_id_factory` must return exactly the same ID; absent/empty/mismatched
IDs fail before graph execution. Conflicting
`binding_kwargs={"is_sessions_enabled": False}` is rejected. The default
non-session path and Basic-tier support are unchanged.

This opt-in deliberately **retains ThreadLock acquisition by default**. No topology is
automatically proven exclusive, and this adapter cannot fence other apps or
queues. Serial processing within a
session is host configuration, not inferred from the session ID. Provision a
session-enabled Standard/Premium entity and set sender `SessionId=thread_id`
before delivery. Configure host message/session renewal budgets and retries;
failures propagate for redelivery and delivery remains at-least-once.

Queue-based execution is an optional delivery pattern, not mandatory production
infrastructure and not automatic per-thread serialization:

1. Provision a **session-enabled** queue or subscription (Service Bus Standard
   or Premium); send related messages with the same application-chosen
    `SessionId` and opt into `session=True` on
   `register_service_bus`. Sessions are off by default.
2. Configure serial processing within each session and derive the checkpoint
    thread ID from the session ID (an optional factory must agree). The adapter
    does not assign a sender's session ID.
3. Session ownership orders messages for **that queue/subscription** only.
   Another queue, subscription, HTTP route or Durable activity can still write
   the same checkpoint. Use the shared distributed `ThreadLock` for those
   writers; align graph name, thread ID, container and marker prefix across apps.
4. Budget lock waiting (`lock_timeout=5.0` by default), graph execution, result
   handling and settlement within broker lock/renewal and Functions limits.
   Broker renewal is host-owned; the adapter does not renew message/session
    locks. At-least-once delivery still requires idempotency and dead-letter handling.

**Isolated session-only topology (experimental).**
`register_service_bus(..., session=True, session_exclusive=True)` explicitly
asserts that one session-enabled entity is the **only writer** of its checkpoint
namespace, including writers in other deployments. Only use it when the broker
guarantees exclusive session ownership for the entire graph and result-handler
execution, and the host processes one message at a time per session. This bypasses
the application ThreadLock, not broker locks. The app rejects native HTTP graph
registration in either order, Platform compatibility, Durable runs, another
Service Bus registration, and batch cardinality. Health routes remain available.
These local checks cannot discover another app, a manually invoked activity,
shared storage used under another graph name, or a session lease lost mid-run.
Keep the default shared **distributed** lock whenever that external isolation or
full-lifetime session ownership cannot be guaranteed. A session ID alone is not
proof; lease expiry can allow a second owner while old user code still executes.

Offline broker-double tests prove adapter routing, application-lock bypass,
same-session exclusion under the double's contract, independent sessions, failure
propagation and redelivery. They cannot prove broker behavior; the live results
below are the evidence for that, and renewal/failover safety must never be
inferred from the double.

#### Live broker proof (2026-11-05, koreacentral, Standard tier)

**Scope and limits.** One Service Bus Standard namespace in `koreacentral`,
session-enabled queue and topic subscription, two **local** Functions hosts
(Core Tools 4.8.0 on Python 3.11.15, `azure-functions` 1.26.0,
`azure-servicebus` 7.15.0, `azure-functions-langgraph` 0.12.2, `langgraph`
1.2.20, extension bundle `[4.*, 5.0.0)`) competing on the same entities, a
probe graph that records per-message start/end timestamps, and a
`MemorySaver` checkpointer. These are point-in-time observations from a
short run, not deployed Function Apps, not Premium tier, not other regions and
not scale-controller behavior. Delivery stays **at-least-once; handlers must be
idempotent**. Entities: `lockDuration` PT1M / `maxDeliveryCount` 10 for the
ordering, handoff and renewal runs; PT30S / 3 for the failure and lock-loss
runs; dead-lettering on. Host settings are the flat `extensions.serviceBus`
keys `maxConcurrentSessions` (8), `maxAutoLockRenewalDuration` (PT5M, or PT20S
for lock loss) and `sessionIdleTimeout` (PT10S); see the
[binding settings](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-service-bus).
Unless noted, each result held on both the queue and the subscription.
The probe's handler had to be patched to run on this runtime: the adapter
registered the trigger parameter as `msg: Any`, which the Python worker refused to
load (`FunctionLoadError`, [#796](https://github.com/yeongseon/azure-functions-langgraph-python/issues/796)),
so the probe annotated it with `azure.functions.ServiceBusMessage`. The results below
are broker and host observations; they do **not** validate loading the unmodified
0.12.2 handler, which is fixed separately in
[#798](https://github.com/yeongseon/azure-functions-langgraph-python/pull/798).

| Scenario | Observed |
|---|---|
| Serial within a session, parallel across sessions (4 sessions x 6 messages, then 8 x 4; 2 s of work each) | Per-session executions never overlapped and completed in send order on both entities, in two runs. Different sessions overlapped heavily (36-132 overlapping interval pairs per run). A session stayed on one host for the whole run; sessions were spread across both hosts in the 8-session run but not always in the 4-session run, so do not assume balanced distribution. |
| Competing-host handoff, host killed mid-session | The other host resumed each affected session about 1 s after the kill (queue and subscription), in order, with no loss. The in-flight message ran **twice** (killed attempt never finished) and its delivery count stayed 1, so delivery count is not a reliable duplicate signal. |
| Competing-host handoff, host frozen (`SIGSTOP`), queue only | The other host took over after about 59 s (the PT1M lock duration) with delivery count 2. When the frozen host resumed (110 s) its old execution finished while the new owner had already run the same message, and its settlement failed with "The session lock has expired". |
| Failure and redelivery (`maxDeliveryCount` 3) | A message that raised once was redelivered immediately (delivery count 2) and succeeded; later messages in the session waited for it. A message that always raised was retried three times, then dead-lettered with `MaxDeliveryCountExceeded`; the rest of the session continued. |
| Auto-renewal within limits (150 s of work, PT1M lock, PT5M renewal) | The run outlived the lock duration 2.5x with no redelivery, no second owner and delivery count 1; the next messages in the session started 0.05-0.1 s after it ended. |
| Session-lock **loss** (120 s of work, PT30S lock, PT20S renewal) | The lock expired about 50 s in and the broker redelivered the same session while the first execution was still running. **Different host:** the second host started the same message at +50 s while the first was still executing (about 70 s of overlap; both completed). **Same host:** the default in-process `ThreadLock` rejected the second delivery (`ThreadContentionError`, retried every ~5 s). In both runs the first execution's settlement failed (session lock expired) after its graph had succeeded, and the queue finished with the message dead-lettered after three deliveries although its graph had completed. In one run the other messages queued behind it were also dead-lettered without ever executing. |
| Session-exclusive (`session_exclusive=True`), queue only | Ordering and parallelism results matched the default. Under lock loss the bypassed application lock allowed **three** concurrent executions of one message (two on the second host) and the next messages in the session ran while the first message was still executing. |

**What this confirms.** The documented warning stands: lease expiry can give a
second owner while old user code still executes, and a session ID plus host
configuration does not prevent it. The default shared lock reduces but does not
remove the risk (it only sees executions in the same process or lock backend).
`session_exclusive=True` removes the application-level guard and therefore
stays an opt-in, experimental assertion; the live run cannot and does not prove
safety under lock loss.

**Operational guidance.**

- Set the host's `maxAutoLockRenewalDuration` above the worst-case graph runtime
  (including lock waiting, result handling and settlement) and keep
  `functionTimeout` consistent with it; the entity `lockDuration` maximum is five
  minutes ([locks and settlement](https://learn.microsoft.com/en-us/azure/service-bus-messaging/message-transfers-locks-settlement)), so rely on renewal rather than lock duration for long runs.
- Treat a settlement failure as "work may have been done": make graph side effects
  idempotent and monitor the dead-letter queue, including for messages that look
  innocent.
- Use a distributed `ThreadLock` backend whenever more than one host can serve a
  session; keep `session_exclusive=True` for topologies you can fence otherwise.

See [Service Bus sessions](https://learn.microsoft.com/en-us/azure/service-bus-messaging/message-sessions)
and the [trigger example](../examples/service_bus_agent/). A plain queue with a
`thread_id` property does not by itself serialize a thread.

<a id="recommended-production-pattern"></a>

### Distributed thread locking

The native invoke/stream endpoints (`POST /api/graphs/{name}/invoke` and `.../stream`) guard checkpointed runs with a thread ID using a **per-thread lock** keyed by `(lock scope, thread_id)`, where the lock scope is the graph name unless the graph's checkpointer reports a storage identity (see [Lock scope and shared checkpointers](#lock-scope-and-shared-checkpointers)). The default `InProcessThreadLock` is single-process only: separate workers, even on one instance, have separate locks.

For shared writers across processes, `LangGraphApp` accepts any object satisfying the [`ThreadLock`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/src/azure_functions_langgraph/locks/base.py) protocol via `thread_lock`. `AzureBlobLeaseThreadLock` is the shipped low-cost distributed choice, requiring only a Blob container rather than an additional database or broker. It is not universally required: a custom backend or an explicitly single-writer topology may fit your deployment. Finite leases naturally expire (15–60 s) after renewal stops; infinite leases require explicit recovery.

> ℹ️ **Background renewal.** `AzureBlobLeaseThreadLock` renews leases in the background by default: a per-instance daemon thread renews every active lease at `lease_duration / 3` intervals until `close()` (or process exit). Pass `auto_renew=False` to opt out — a finite lease then silently expires mid-execution as it did before renewal support, and construction emits a `UserWarning` so the trade-off is visible. Infinite leases (`lease_duration=-1`) never need renewal but must be broken manually if a host crashes.
>
#### Lock scope and shared checkpointers

Two graphs that write the same checkpoint storage collide on a `thread_id` (and checkpoint namespace), so they must not run at once. The thread lock is therefore keyed by a *lock scope* derived from the graph's **own checkpointer**, never from which graphs happen to be registered:

- A checkpointer may expose an optional `lock_scope_identity` string naming its physical storage. The bundled `AzureBlobCheckpointSaver` reports `azure-blob:<account>/<container>` (checkpoint blobs are not prefixed, so the container is the collision scope). Every graph on that storage gets the scope `storage-<hash of the identity>`, regardless of graph name, of other registrations, of the app (`LangGraphApp` or `StreamingLangGraphApp`) and of the process. Registering another graph later cannot change an existing graph's scope.
- A graph with no checkpointer, a LangGraph sentinel (`True`/`False`), or a checkpointer that exposes no `lock_scope_identity` (SQLite, Postgres, Cosmos DB and custom savers today) keeps its **graph name** as the scope, exactly as before. Sharing between such graphs **cannot be detected**: do not rely on the lock to serialize two such graphs that write the same database or file; share one graph, or serialize them another way. Custom savers may opt in by exposing a deterministic `lock_scope_identity` property.
- HTTP graphs and Service Bus triggers resolve a lock by name. Registering the same name on both surfaces with checkpointers on *different* storage raises `ValueError`, because one name cannot map to two scopes. Use distinct names.
- Each acquired token is bound to the scope it was acquired under; release and ownership guards always use that scope.
- The same scope is used by every surface that takes the thread lock: native invoke/stream, `StreamingLangGraphApp`, Platform runs and state updates, Service Bus and Durable activities. Platform `ThreadStore` CAS is unchanged and remains additional to the thread lock.
- The lock is per thread, so it also covers every checkpoint namespace of that thread (a superset of the physical collision scope).
- Owner-token release and `OwnershipGuardProvider` behave as before; only the `graph_name` argument handed to the backend is the scope. `AzureBlobLeaseThreadLock` therefore sees the scope in its key (marker blob `thread-locks/<scope>/<thread_id>`).

Limits: this adds no storage-side fencing. The lease-loss limits described below still apply and nothing here provides exactly-once checkpoint writes. A checkpointer that does not report an identity, or two storages that alias the same data under different account/container names, are not detected.

> ⚠️ **Rolling deployments and mixed fleets.** The lock key changes for **every graph whose checkpointer reports an identity** (today: every graph using `AzureBlobCheckpointSaver`), even a graph that shared nothing: before, writers locked `<graph>`; now they lock `storage-<hash>`. Graphs without an identity keep their key. During a rollout, an old instance locks `<graph>` while a new instance locks `storage-<hash>`, so **previously serialized writes to the same thread can overlap** between old and new instances, including for a single graph, and old instances still do not exclude each other across graphs. For the Blob backend the marker blob also differs. Mixed old/new fleets (or a rollback) have the same exposure in reverse. Drain or pause writes for the affected threads while rolling out, or stop all old instances before starting new ones. After the rollout every instance agrees. Changing which checkpointer a graph uses later changes its scope the same way.

#### Lease lifecycle (AzureBlobLeaseThreadLock)

```mermaid
stateDiagram-v2
    [*] --> NoMarker
    NoMarker --> Unleased: _ensure_marker (upload_blob, overwrite=False)
    Unleased --> Leased: acquire_lease succeeds
    Unleased --> Unleased: 409 LeaseAlreadyPresent (held elsewhere)\nnon-blocking returns False / blocking retries
    Leased --> Leased: auto_renew=True — renew every lease_duration/3
    Leased --> Unleased: release() (lease.release)
    Leased --> Unleased: close() releases all active leases
    Leased --> Unleased: auto_renew=False — finite lease expires mid-run
    Leased --> Unleased: host crash — finite lease expires on service
```

With `auto_renew=True` (default) a daemon thread keeps the lease alive, so
execution time is not bounded by `lease_duration`. With `auto_renew=False` a
finite lease silently expires mid-execution (construction emits a `UserWarning`)
and another instance may acquire the same lock. Infinite leases
(`lease_duration=-1`) never expire and must be broken manually after a crash.
The `acquire(..., timeout=...)` budget bounds contention waiting, not graph
execution, checkpoint I/O, network calls or cleanup. SDK request budgets and
lease lifetime must be considered separately.

#### Blob lease safety and recovery

The [0.13 evaluation (#697)](https://github.com/yeongseon/azure-functions-langgraph-python/issues/697)
retains automatic bounded renewal and the compatible `ThreadLock` protocol.
There is **no default change or migration**. A fixed 60-second lease is not a
safe replacement for graphs that may run longer. The
[Functions HTTP response limit](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-http-webhook-trigger#limits)
does not stop execution; a disconnected client or acquisition `timeout` is not
a graph deadline either.

| Configuration | Lifecycle | Failure / recovery |
| --- | --- | --- |
| Finite, `auto_renew=True` (default) | Acquire marker lease; renew on ticks of `lease_duration / 3`; owner-token release after work finishes | Transient failures retry on later ticks; three consecutive failures or definitive loss mark local ownership lost. Another host may acquire once the service lease expires/is broken, even while the old graph runs. |
| Finite, `auto_renew=False` | Acquire, warn, no daemon/pool; release if work finishes before expiry | Lease can expire mid-run with no notification or cancellation. Only consider for explicitly bounded work with enforceable cancellation, completed cleanup and storage-side stale-write fencing; this adapter does not supply that fence. |
| Infinite, `lease_duration=-1` | Acquire, no daemon/pool regardless of `auto_renew`; explicit release/close | No natural expiry; crash or failed release can strand the lease indefinitely. Use the recovery procedure below. |

The lease covers a **lock marker**, not the graph's checkpoint blobs. The
opaque token passed to `release()` prevents stale local release, not stale
checkpoint writes. None of these modes automatically stops or fences an
in-flight graph. A lost entry remains locally occupied until release, protecting
that lock object only, not another host or even a separately constructed lock.
An infinite lease can also lose exclusion through an operator break or early
close. Do not treat a pre-write ownership check as a fence: a lease can expire
between that check and the write; rejection must be atomic with the write. The
[opt-in guard](#opt-in-guard-for-blob-checkpoint-writes-790) is such a check: it
reduces writes after *detected* loss and is not a fence.

Renewal uses a bounded 16-worker pool and a tick wait timeout, so one stalled
call need not stall unrelated leases when capacity remains. The timeout does
**not** abort a running SDK request, and repeated hangs can exhaust workers and
accumulate queued work. Configure client `connection_timeout`, `read_timeout`
and retry budgets to fit the lease safety margin; Azure's operation `timeout`
is server-side, not an end-to-end client deadline. Slow ticks plus retries are
not a guarantee of two successful retries before expiry. Alert on renewal-loss
warnings and stop accepting conflicting work while investigating.

`close()` is terminal and best-effort: it signals shutdown, joins the daemon
for at most five seconds, cancels queued renewals without waiting for running
SDK calls, clears local entries, and attempts to release non-lost leases.
Release errors are logged at DEBUG and swallowed; a locally lost lease is not
released on the service and may still be held after a late successful renew.
Finite leases eventually expire after the final renewal; infinite leases do
not. Shutdown must **drain graph execution and checkpoint writes before close**;
closing the lock does not cancel them. Async cancellation helpers retain sync
worker ownership until completion, but cannot kill a hung Python thread.

**Infinite-lease crash recovery (operator procedure):**

1. Quiesce ingress and all workers that could execute the affected thread,
   including other instances, old deployments and background tools. Establish
   that the old writer cannot resume; if that cannot be established, keep
   ingress paused rather than breaking a possibly live owner's lease.
2. Identify the exact marker in the configured container/prefix:
   `{blob_prefix}{percent_encoded_graph_name}/{percent_encoded_thread_id}`.
   Confirm deployment/storage identity and preserve diagnostics. Do not break
   every lease in the container or delete checkpoint data.
3. With an authorized Blob client, call
   `BlobLeaseClient(marker_blob_client).break_lease(lease_break_period=0)`.
   A break requires no owner lease ID; allow any service-reported break period
   to finish before reacquisition. Scope operator access to the lock container.
4. Inspect/reconcile partially written state and non-idempotent side effects,
   then restart workers and resume ingress. `reset_stale_locks()` on the Table
   store does not break Blob marker leases. Never automate a break based only
   on elapsed time: that recreates the unsafe fixed-lease failure mode.

Controlled two-instance fake-lease tests cover long execution, renewal loss,
failed close, acquisition timeout and running-worker cancellation. They model
service time without sleeping through a real TTL and are **not** real-Azure
certification. Existing transient-failure, isolated-renewal and close/acquire
race regressions remain unchanged. See
[Azure lease limits and break semantics](https://learn.microsoft.com/en-us/rest/api/storageservices/lease-blob)
and the [Python BlobLeaseClient API](https://learn.microsoft.com/en-us/python/api/azure-storage-blob/azure.storage.blob.blobleaseclient).

#### Operating envelope for long-running graphs (characterized, #765)

Each statement below is pinned by a named test in
`tests/test_lease_loss_characterization.py`. The tests run two fake lock hosts
and the real `AzureBlobCheckpointSaver` over in-memory containers with virtual
service time, so this is **mock/fake-only evidence, not real-Azure
certification**, and the tests pin *current* behavior rather than a guarantee.

| Observed behavior (current) | Test |
| --- | --- |
| Once A's lease expires and B acquires the lock, a checkpoint `put` still running in A is accepted. A and B then hold two branches under the same parent, and the "latest" lookup can resolve to the stale writer's checkpoint id. | `test_lock_exclusion_ends_at_expiry_but_stale_graph_can_still_write_checkpoints` |
| The saver makes no conditional write: a stale owner writing the same checkpoint id replaces the new owner's content (last writer wins). | `test_same_checkpoint_id_is_last_writer_wins_without_conditional_write` |
| A stale owner's `put_writes` attach to the new owner's checkpoint as pending writes. | `test_stale_pending_writes_are_attached_to_the_new_owners_checkpoint` |
| After a definitive renewal loss the local entry is marked lost, a `WARNING` is logged, and the same lock object refuses to re-acquire that key. Nothing stops the graph still running under the old token. | `test_definitive_renewal_loss_marks_lost_and_keeps_key_locally_occupied` |
| Releasing or closing a lost entry (with the right token; a wrong token leaves the entry in place) drops only local bookkeeping. It never releases the service lease, so a newer owner keeps it and a third contender stays excluded. | `test_lost_cleanup_never_disturbs_the_newer_owner` (`release` and `close` variants) |
| Transient renewal failures do not mark ownership lost immediately. Until the failure threshold is reached, the old host still believes it owns the key although another host already holds the service lease; local state lags the service. | `test_transient_renewal_misses_mark_lost_only_after_threshold_and_handoff_follows` |

A controlled **real-Azure** probe (three runs on 2026-11-05; a throwaway script
kept outside the repository) showed the same effect against a real storage
account. After the first owner's 15-second lease lapsed, a second owner acquired
the lock and wrote. The first owner's lease renewal was then rejected (HTTP 409,
`LeaseIdMismatchWithLeaseOperation`) and so was its upload to the lock marker
with the old lease id (HTTP 412, `LeaseIdMismatchWithBlobOperation`), but its
checkpoint `put()` was accepted and `latest.json` pointed at the stale writer's
checkpoint. The service enforces the lease on the marker blob only; the saver's
uploads are unconditional. This is one controlled interleaving per run, not a
production incidence rate, and not Azurite evidence. See
[DESIGN.md, section 15](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md#15-blob-stale-writer-decision-record-765).

What this means for operators:

- The Blob lease gives mutual exclusion for **lock acquisition** only. It is
  not checkpoint-level fencing: there is no enforceable write exclusion for a
  graph that outlives its lease.
- By default the renewal-loss `WARNING` log and the local lost flag are
  **telemetry**: they neither cancel the graph nor block its checkpoint writes.
  Alert on them, and treat the affected thread's checkpoints as possibly forked.
  The [opt-in guard](#opt-in-guard-for-blob-checkpoint-writes-790) turns the lost
  flag into a rejection of later checkpoint writes, which narrows that exposure
  but does not close it.
- Drain graph execution and checkpoint writes before calling `close()`;
  closing the lock does not cancel them (see above).
- Do not describe the Blob-lease and Blob-checkpointer combination as a
  universal single-writer guarantee.
- **Decision
  ([DESIGN.md, section 15](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md#15-blob-stale-writer-decision-record-765),
  #791).** Lease renewal stays. A storage-level fence is deferred, not rejected:
  no design reviewed so far enforces it at bounded cost without a new storage
  protocol. The mitigation (#790) is the opt-in guard described in
  [Opt-in guard for Blob checkpoint writes](#opt-in-guard-for-blob-checkpoint-writes-790):
  it rejects Blob checkpoint writes after the lock has *detected* loss. It is
  off by default and it is not fencing: detection lags, a check can pass just
  before an upload, and nothing stops the stale graph or its side effects
  outside the checkpoint store.
- **Alerting.** The lock logs lease-state changes at `WARNING` on the logger
  `azure_functions_langgraph.locks.azure_blob`. "Transient failure renewing
  Azure Blob lease ..." is an early sign: the lease is not yet considered lost.
  "... is lost (definitive lease-loss on renew) ..." and "... failed renewal N
  consecutive times; treating as lost ..." mean the lock now treats ownership as
  lost and another instance may acquire it. Alert on those two, correlate them
  by graph and thread ID with the run telemetry of the same thread, and treat a
  match as a suspected overlap, not proven corruption. With the opt-in guard
  enabled, the first operation it rejects in each acquisition is also logged at
  `WARNING` (see below); alert on that as well.
- **Deleting a thread.** `delete_thread()` and `adelete_thread()` remove every
  blob under the thread's prefix with no lease condition, so run them only while
  no writer for that thread can be active.
- **Other checkpoint backends.** The PostgreSQL and Cosmos DB helpers wrap the
  upstream savers and pass them no lease or ownership identity, so choosing them
  does not by itself reject a stale owner's write: whatever atomicity the
  upstream backend provides concerns partial writes, not a logically stale
  graph. The #791 decision prefers the PostgreSQL integration (the Cosmos DB
  helper is deprecated for credential handling) over a larger Blob protocol
  where overlapping owners must not write the same state, but verify
  backend-specific fencing, or prevent takeover until the old workers have
  stopped, if you need that property.

```python
import azure.functions as func
from azure.identity import DefaultAzureCredential
from azure.storage.blob import ContainerClient

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.locks import AzureBlobLeaseThreadLock

container = ContainerClient(
    account_url="https://<account>.blob.core.windows.net",
    container_name="langgraph-locks",
    credential=DefaultAzureCredential(),
)
# Provision this container once via deployment infrastructure, not on cold start.

app = LangGraphApp(
    auth_level=func.AuthLevel.FUNCTION,
    thread_lock=AzureBlobLeaseThreadLock(
        container_client=container,
        lease_duration=60,  # seconds; 15–60 or -1 for infinite
        blob_prefix="thread-locks/",
    ),
)
```

Install `azure-functions-langgraph[azure-blob,azure-identity]` for this wiring.
Grant `Storage Blob Data Contributor` scoped to the lock container. The backend
creates marker blobs as well as acquiring leases; `Storage Blob Delegator`
alone does not grant those data operations. Keep the client/credential alive
with the lock; drain graph work before closing the lock and then its clients.

**Scale-out matrix.**

| Backend | Distributed? | Infra required | Failure mode | Use case |
| --- | --- | --- | --- | --- |
| `InProcessThreadLock` (default) | No | None | Lock lost on worker restart; racing processes get separate locks | Local dev, explicitly single-process deployment |
| `AzureBlobLeaseThreadLock` | Yes — Azure Blob lease CAS | One Blob container | Finite expiry after renewal stops; renewal loss can admit another writer while old work continues | Shared writers across processes/hosts; default finite lease is 60 seconds with renewal, not a graph deadline |
| Custom `ThreadLock` implementation | Yours to design | Yours to provision | Yours to reason about | Redis, Cosmos DB, Postgres advisory locks, etc. |

**Safety guard — `AZFUNC_LANGGRAPH_LOCK_BACKEND`.** In multi-instance environments, set this environment variable to `distributed` (or any non-empty value other than `inprocess`). When the value indicates a distributed backend is required and `thread_lock` resolves to the default `InProcessThreadLock`, `LangGraphApp.__post_init__` raises `RuntimeError` at construction — turning a silent-race deployment mistake into a fail-fast startup error. Set the value to `inprocess` (or leave it unset) in single-instance environments; the guard passes for any wired custom backend regardless of the environment value. The same rule is re-evaluated when `app.function_app` is built, so a lock or variable changed after construction is still caught; see [Topology validation](#topology-validation-880).

**Safety guard — `AZFUNC_LANGGRAPH_THREAD_STORE` (platform-compat).** The thread *store* has the same scale-out footgun as the lock: when `platform_compat=True` and no store is supplied, `LangGraphApp` defaults to the per-instance `InMemoryThreadStore`, so on Azure scale-out (Consumption / Elastic Premium) each worker keeps its own threads and state diverges across instances. Two layered guards mirror the lock-backend precedent:

- **Warn by default on Azure.** When the process looks Azure-hosted (the host sets `WEBSITE_INSTANCE_ID` / `WEBSITE_SITE_NAME`) and the final configured store is still the in-memory default, building `app.function_app` emits a `RuntimeWarning` pointing at `AzureTableThreadStore`. Local development (`func start`, where those markers are absent) stays warning-free.
- **Fail-fast when declared.** Set `AZFUNC_LANGGRAPH_THREAD_STORE=distributed` (or any non-empty value other than `inmemory`) in Function App settings. Validation runs when `app.function_app` is built, after the public `app.thread_store` setter can supply the production store, and raises before routes can be served if the final configured store is still `InMemoryThreadStore`. Since 0.13.0 (#742) the check is also triggered by `AZFUNC_LANGGRAPH_LOCK_BACKEND` set to any non-empty value other than `inprocess` (for example `distributed`), even when a distributed `thread_lock` is already wired, because a distributed lock does not share Platform thread records; before 0.13.0 only `AZFUNC_LANGGRAPH_THREAD_STORE` triggered it. It applies only with `platform_compat=True`.

```python
# Multi-instance production: fail-fast if the in-memory default slips through.
# App setting: AZFUNC_LANGGRAPH_THREAD_STORE=distributed
app = LangGraphApp(platform_compat=True, auth_level=func.AuthLevel.FUNCTION)
app.thread_store = AzureTableThreadStore.from_connection_string(...)  # required
func_app = app.function_app  # validates the final store, then builds routes
```

Set `thread_store` before the first `function_app` access. The setter remains
supported after an earlier access as well: it invalidates the cached
`FunctionApp`, and the next `function_app` access validates the replacement
store and rebuilds all routes against it. Keep the exported module-level
Functions app assignment last so Azure never receives the superseded route
object.

#### Topology validation (#880)

`LangGraphApp` and `StreamingLangGraphApp` derive one immutable internal plan from the *final* configuration (constructor arguments, registrations, the thread store and lock actually wired, and the environment) and validate it once when `app.function_app` is built, before any route exists. A rejected configuration exports no routes and runs no graph. No constructor parameter or public import changed; the plan is private.

Hard errors are limited to configurations that are unsafe by construction or by the operator's own declaration. Anything that only *suggests* scale-out is a `RuntimeWarning`, because the instance count cannot be proven.

| Rule | Severity | Raised when | Evidence |
| --- | --- | --- | --- |
| `mixed-auth` | `ValueError` | Platform or Durable routes are enabled and a graph's `auth_level` is stricter than the app-level one | Those routes are protected only by the app-level key, so the graph's key is bypassed (#854) |
| `lock-backend-declared` | `RuntimeError` | `AZFUNC_LANGGRAPH_LOCK_BACKEND` declares a distributed backend but `thread_lock` is the default `InProcessThreadLock` | The operator declared several writers; a process-local lock excludes none of them. Also raised at construction |
| `thread-store-declared` | `RuntimeError` | `platform_compat=True`, a distributed deployment is declared (either variable), and the store is the per-instance `InMemoryThreadStore` | Thread records would diverge per instance; a distributed lock does not share them (#742) |
| `process-local-checkpointer-declared` | `RuntimeError` | A distributed deployment is declared and any registered graph (HTTP, Service Bus, Durable) uses an `InMemorySaver` checkpointer | Checkpoints live in one process: other instances, restarts and Durable activities on another worker never see them |
| `thread-store-hosted` | `RuntimeWarning` | `platform_compat=True`, in-memory store, Azure host markers present | As above, but scale-out is only suspected |
| `process-local-checkpointer-hosted` | `RuntimeWarning` | Azure host markers present and a graph uses `InMemorySaver` | State is lost on restart and diverges if the app scales out |
| `inprocess-lock-hosted` | `RuntimeWarning` | Azure host markers present and a checkpointed graph is serialized only by the default `InProcessThreadLock` | One Azure instance may run several worker processes, and the plan may scale out |

**Override and local development.** There is no new setting. Leave both variables unset for local development, where nothing is rejected and nothing warns. To assert a single-writer deployment on Azure, set `AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess` (or `AZFUNC_LANGGRAPH_THREAD_STORE=inmemory`): this suppresses the two new hosted warnings (`process-local-checkpointer-hosted`, `inprocess-lock-hosted`). The existing `thread-store-hosted` warning is unchanged and still follows the host markers. To clear a hard error, wire the shared backend or unset the declaration.

**Why deployment detection is not a hard guard.** `WEBSITE_INSTANCE_ID` and `WEBSITE_SITE_NAME` are App Service platform variables: present on a single-instance plan (so they do not prove scale-out) and absent on container-based hosts (so absence does not prove local). `AZURE_FUNCTIONS_ENVIRONMENT` defaults to `Production` when unset, is set to `Development` by Core Tools locally but is an ordinary app setting in Azure, and `FUNCTIONS_WORKER_RUNTIME` is also set by `local.settings.json`. None identifies local development reliably, so detection only drives warnings, and the explicit declarations above remain the only hard-guard trigger.

Not changed: lock scope semantics, route-prefix and `Content-Location` semantics, and the late-registration rejection (#868). Statelessness is never rejected: stateless graphs, native-only apps and valid local examples build without findings.

Expected outcomes (checked by `tests/test_topology_truth_table.py`, which builds each row and fails if this table drifts). *Declaration* is the environment setting; *Checkpointer* `shared` is any non-`InMemorySaver` saver; *mixed* auth is an `ANONYMOUS` app with a `FUNCTION` graph.

<!-- topology-truth-table:start -->
| Surface | Hosting | Declaration | Checkpointer | Lock | Platform store | Auth | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| native | local | none | none | in-process | n/a | uniform | OK |
| native | local | none | shared | in-process | n/a | uniform | OK |
| native | local | none | process-local | in-process | n/a | uniform | OK |
| native | hosted | none | none | in-process | n/a | uniform | OK |
| native | hosted | none | shared | in-process | n/a | uniform | Warning `inprocess-lock-hosted` |
| native | hosted | none | shared | distributed | n/a | uniform | OK |
| native | hosted | none | process-local | in-process | n/a | uniform | Warning `process-local-checkpointer-hosted` |
| native | hosted | inprocess | shared | in-process | n/a | uniform | OK |
| native | hosted | inprocess | process-local | in-process | n/a | uniform | OK |
| native | local | lock=distributed | none | in-process | n/a | uniform | **Error** `lock-backend-declared` |
| native | local | lock=distributed | shared | distributed | n/a | uniform | OK |
| native | local | lock=distributed | process-local | distributed | n/a | uniform | **Error** `process-local-checkpointer-declared` |
| native | local | store=distributed | shared | in-process | n/a | uniform | OK |
| native | hosted | none | shared | in-process | n/a | mixed | Warning `inprocess-lock-hosted` |
| platform | local | none | shared | in-process | in-memory | uniform | OK |
| platform | hosted | none | none | in-process | in-memory | uniform | Warning `thread-store-hosted` |
| platform | hosted | none | shared | in-process | in-memory | uniform | Warning `thread-store-hosted`, `inprocess-lock-hosted` |
| platform | hosted | none | shared | distributed | distributed | uniform | OK |
| platform | hosted | none | shared | in-process | distributed | uniform | Warning `inprocess-lock-hosted` |
| platform | local | lock=distributed | shared | distributed | in-memory | uniform | **Error** `thread-store-declared` |
| platform | local | store=distributed | none | in-process | in-memory | uniform | **Error** `thread-store-declared` |
| platform | local | store=distributed | process-local | in-process | distributed | uniform | **Error** `process-local-checkpointer-declared` |
| platform | local | none | shared | in-process | in-memory | mixed | **Error** `mixed-auth` |
| platform | local | store=distributed | shared | in-process | in-memory | mixed | **Error** `mixed-auth` |
| durable | local | none | shared | in-process | n/a | uniform | OK |
| durable | hosted | none | process-local | in-process | n/a | uniform | Warning `process-local-checkpointer-hosted` |
| durable | hosted | none | shared | distributed | n/a | uniform | OK |
| durable | local | lock=distributed | shared | in-process | n/a | uniform | **Error** `lock-backend-declared` |
| durable | local | store=distributed | process-local | in-process | n/a | uniform | **Error** `process-local-checkpointer-declared` |
| durable | local | store=distributed | shared | in-process | n/a | uniform | OK |
| durable | local | none | shared | in-process | n/a | mixed | **Error** `mixed-auth` |
| service_bus | local | none | shared | in-process | n/a | uniform | OK |
| service_bus | hosted | none | none | in-process | n/a | uniform | OK |
| service_bus | hosted | none | shared | in-process | n/a | uniform | Warning `inprocess-lock-hosted` |
| service_bus | hosted | none | process-local | in-process | n/a | uniform | Warning `process-local-checkpointer-hosted` |
| service_bus | local | lock=distributed | process-local | distributed | n/a | uniform | **Error** `process-local-checkpointer-declared` |
| streaming | local | none | shared | in-process | n/a | uniform | OK |
| streaming | hosted | none | shared | in-process | n/a | uniform | Warning `inprocess-lock-hosted` |
| streaming | local | lock=distributed | none | in-process | n/a | uniform | **Error** `lock-backend-declared` |
| streaming | local | store=distributed | process-local | in-process | n/a | uniform | **Error** `process-local-checkpointer-declared` |
| streaming | hosted | inprocess | process-local | in-process | n/a | uniform | OK |
<!-- topology-truth-table:end -->

Only one error is raised per build; a rejection also precedes every warning, so a rejected row lists a single rule (for example, `mixed-auth` wins over `thread-store-declared`).

**Scoped Azure evidence, not universal certification.** The existing opt-in
Y1 / Python 3.12 run is recorded in
[PR #973](https://github.com/yeongseon/azure-functions-langgraph-python/pull/973).
A [manual Flex / Python 3.12 observation](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/e2e_topology_app/README.md#manual-flex-evidence-2026-11-27-utc)
reused the same candidate-wheel payload and passed eight safe/refusal/recovery/
warning phases. All three unsafe modes returned only 404 for four probed routes
in bounded post-restart windows. Two always-ready HTTP instances were configured,
but actual multi-instance routing was not observed. The owned Application
Insights diagnostic query failed, so Azure diagnostic delivery remains unproven.
Neither run observes every route or the full settings-change transition, proves
checkpoint fencing, or supplies a maintainer compatibility classification.

#### Opt-in guard for Blob checkpoint writes (#790)

Off by default. When enabled, the Blob lock hands every run a small **guard bound
to that run's own lock token**, and `AzureBlobCheckpointSaver` checks it
immediately before **every** blob upload (`put`, `put_writes`, `aput`,
`aput_writes`, including the async fallback that runs the sync code in a
thread). Once the lock has *detected* that the token no longer owns the thread,
the write is refused with `ThreadLeaseLostError` instead of being sent. The
adapter also checks the guard once more when a run finishes, so a run that ended
after detected loss is not reported as a success.

**This reduces writes after detected loss. It is not fencing.** Detection lags,
a check can pass an instant before the upload it protects, and nothing stops the
stale graph or its side effects outside the checkpoint store.

A pending write whose slot already exists (a retried `put_writes` / `aput_writes`)
is also checked first: ordinary write slots are created with one create-only upload
(`overwrite=False`), and a slot that already exists is left untouched by the service.
A writer that has *detected* loss therefore gets `ThreadLeaseLostError` for a retry
too, instead of the earlier silent skip; the stored data is the same either way.

```python
lock = AzureBlobLeaseThreadLock(
    container_client=lock_container,
    guard_checkpoint_writes=True,  # default False
)
checkpointer = AzureBlobCheckpointSaver(
    container_client=checkpoint_container,
    require_ownership_guard=True,  # optional, default False: fail closed
)
app = LangGraphApp(thread_lock=lock)
```

**What counts as detected loss** (`ThreadLeaseLostError.reason`):

| `reason` | Meaning |
| --- | --- |
| `lost` | Renewal failed definitively (lease id mismatch, lease gone, HTTP 412) or three consecutive renewals failed. |
| `released` | The token was already released, or the lock was closed. |
| `superseded` | The same key is now held under a newer token in this process. |
| `missing` | Only with `require_ownership_guard=True`: a write arrived with no guard. |

**What is not detected.** The lock reports only what it already tracks. It does
not infer expiry from elapsed time, because the renewal timestamp is recorded by
the local renewal thread, not by the service. A frozen or suspended host, a
starved renewal thread, a renewal call that is slow but has not failed yet,
`auto_renew=False` and infinite leases (`lease_duration=-1`) can therefore leave a
lost lease undetected until the next failed renewal tick, or for good. Creating
the lock with `guard_checkpoint_writes=True` together with either of the last two
emits a `UserWarning` for that reason.

**Where it applies.** Every boundary that takes the lock token and then runs the
graph or changes thread state: native invoke and stream (sync and async),
Platform runs and `POST /threads/{id}/state`, `StreamingLangGraphApp`, the Durable
activity, and Service Bus triggers (not `session_exclusive=True`, which takes no
lock). Reads, `delete_thread()`, `adelete_thread()` and the retention helpers are
not guarded.

**What the caller sees when the guard rejects** (the error can surface while the
run executes or when it finishes):

| Surface | Outcome |
| --- | --- |
| Native invoke, true-streaming invoke | `500` `Graph execution failed`; `on_run_failed` receives the `ThreadLeaseLostError`. |
| Native stream, true streaming, Platform `runs/stream` | An `event: error` frame, then `event: end` (the HTTP status is already 200); Platform thread status ends `error`. |
| Platform `runs/wait` | `500`; thread status `error`. |
| Platform `POST /threads/{id}/state` | `500` `Internal error updating thread state`; thread status `error`. |
| Durable activity | `activity_status: "error"` with `error.type` `ThreadLeaseLostError` and the fixed message `The run failed.`. |
| Service Bus | The exception propagates, so the Functions runtime applies its normal retry and dead-letter policy; the result handler does not run. |

The error message is a fixed sentence without thread ID, graph name or token, so
it is safe to return to a client; use the exception attributes for diagnostics.

**Read the error correctly.**

- It reports a locally detected condition. It is **not proof** that a stale write
  happened, and it does **not** undo checkpoints the run already committed: the
  run may have persisted all of its state before the loss was noticed.
- Do not blindly retry non-idempotent work after it. A redelivered Service Bus
  message or a client retry starts a new execution that can repeat tool calls and
  side effects the first one already performed.
- The guard rejects checkpoint writes; it does not stop the node that is running.
  With LangGraph's default `durability="async"` saves happen in the background,
  so a rejected save can surface after the next superstep has started; with
  `durability="exit"` saves happen once per graph execution, when it exits (a
  checkpointed subgraph exits separately), and that save is the one rejected.
  Effects outside the checkpoint store are unaffected either way.
- A check can pass an instant before the upload it protects and the upload can
  still be accepted. The fake-backed `test_a_check_can_pass_just_before_an_upload_that_is_then_accepted`
  reproduces that window.

**`require_ownership_guard=True`.** The saver then fails closed: a write that
arrives without a guard is rejected with `reason="missing"` before anything is
uploaded. Enable it only when every writer of that checkpoint container holds a
guard-capable lock. These writes carry no guard and are rejected: runs under a
lock without the capability (`InProcessThreadLock`, a custom lock) or with
`guard_checkpoint_writes=False`, Service Bus `session_exclusive=True` runs, and
direct writes outside the adapter that bring no guard of their own (a
maintenance script, or your own `graph.invoke(...)` whose config has none).
Platform state updates are covered by the adapter. A direct
`graph.update_state(...)` outside it can lose a guard you did pass:
`as_node="__copy__"` rebuilds its config from the stored checkpoint, so it is
rejected with `reason="missing"`, which is the gap this mode makes visible.

**Operating it.**

- Alert on the lease-lost warnings above and on `Ownership guard rejected an
  operation for <graph>/<thread> ...` (logger
  `azure_functions_langgraph.locks.azure_blob`, `WARNING`, normally once per
  guard, that is once per run; concurrent first rejections can log it twice, and
  later rejections log at `DEBUG`). Correlate by graph and thread ID with the run
  telemetry; the failed run's observer event carries `ThreadLeaseLostError`.
- Drain graph work before `close()`: after `close()` every guard reports
  `released`, so a straggling checkpoint write is rejected.
- Turning it off restores the previous behavior: set
  `guard_checkpoint_writes=False` (the default) **and**, if you enabled it,
  `require_ownership_guard=False` (also the default). Both are constructor
  settings, not live switches, so redeploy. A saver that still requires a guard
  rejects every unguarded write with `reason="missing"`. There is no storage
  format change, so there is no migration and no rollback restriction.
- A custom `ThreadLock` can take part by implementing
  `ownership_guard(graph_name, thread_id, token)` (`OwnershipGuardProvider`) and
  returning an object whose `check()` is cheap and never blocks.
- Locks and checkpoint backends keep their Beta label; this opt-in feature
  carries the same tier.

### Interaction with Platform-compatible runs

The shared `thread_lock` guards native checkpointed invoke/stream, checkpointed
Durable activities and Service Bus runs with a thread ID, plus threaded
Platform runs and Platform state updates. Platform runs/state updates acquire
the store run lock **after** the shared lock. `AzureTableThreadStore` uses ETag
CAS for status/assistant binding, but native and trigger runs do not acquire it.
If the store run lock cannot be taken because of an unexpected storage error, a
state update attempts to release the shared lock and returns a sanitized HTTP
500; the original error is logged. A release that itself fails is logged and
does not replace that response, and the shared lock is then left to its backend's
own recovery (for a Blob lease, see the recovery procedure above). If the store
committed the acquisition before the error surfaced, the thread stays `busy`
until `reset_stale_locks` reclaims it. A state update is one synchronous
`update_state` call, and the handler does **not** start the store-lock renewal
worker that runs use, so it does not refresh the row while the update executes:
keep `reset_stale_locks(older_than_seconds=...)` above the longest state update
you expect, not only above the longest run. If the row is reclaimed anyway, or
another run acquires the thread, while `update_state` is running, the update's
own release is refused as stale and the handler answers the sanitized HTTP 500
`Internal error releasing thread state lock` instead of success; the update
itself is not rolled back. The bundled stores report this exactly, even when the
reclaim left the thread at the status the update asked for, and a custom store
that cannot say so is judged by the returned thread alone (see the adapter
reference).

A state update goes back to the thread's prior status (`idle`, `interrupted` or
`error`), so it reads the thread **again after taking the shared lock** and before
the store lock overwrites the status with `busy`. Under a distributed
`ThreadLock` a run holds that lock for its whole duration, so the second read
shows the status the run left and the update keeps it. With the process-local
default lock a run in another instance does not hold it, and a run that starts
and finishes between the second read and the store acquisition can still have its
terminal status replaced; use a distributed lock when several instances write one
thread. A thread that reads `busy` on either read is refused with `409`.

- **Native-only:** choose a checkpointer and distributed `ThreadLock` for shared
  writers. A Platform `ThreadStore` is not required.
- **Platform-only:** use a distributed store for shared thread metadata and its
  atomic run-lock contract. Wire a distributed `ThreadLock` when requiring
  cross-process exclusion through that common protocol.
- **Mixed surfaces/apps:** use the same distributed lock backend, marker
  container/prefix and `(graph_name, thread_id)` mapping for every checkpoint
  writer, plus a distributed store for the Platform surface. A Table run lock
  alone does not cover native HTTP, Durable or Service Bus. Separate graph names
  sharing one checkpoint namespace do not automatically share a lock key.

Direct checkpointer writes, maintenance jobs and external graph callers must
join the same exclusion scheme or run only while writers are quiesced. Neither
store-owner tokens nor Blob marker leases atomically fence checkpoint writes
after lease loss. Preserve the cancellation/drain warnings above.

### Platform run-lock recovery

Table run locks and Blob marker leases are distinct resources. Platform run
handlers renew store ownership every 20 seconds; renewal failure is retained
for cleanup and returns a sanitized HTTP 500 instead of successful completion.
A release the store refuses as stale (the run no longer owned the thread, for
example after a reclaim or a newer owner) is reported the same way: HTTP 500 and
one failed observer event, not a completion. The store's stale-token no-op itself
is unchanged. The bundled stores report exactly whether the release was applied, so
this holds even when a reclaim left the thread at the status the run asked for, or
another run acquired it and finished first; a custom store that cannot say so is
judged by the returned thread alone (see the adapter reference).
Owner-token checks and ETag CAS prevent an old release from clearing a newer
store owner; release retries conflicts up to three times, and a renewal that
loses its conditional write to an unrelated write (for example a metadata
update) re-reads the row and tries again, for at most three attempts, while it
still owns the thread. An isolated write therefore does not fail a live run;
three conflicting writes in a row still fail the renewal and the run ends with
the sanitized HTTP 500. A release or renewal
also requires the thread to still be `busy`. Failed persistence or
release can leave a row `busy`. A host crash may skip cleanup entirely.

Schedule `thread_store.reset_stale_locks(older_than_seconds=600)` from a Timer
function only with a threshold comfortably above the longest expected run, and
establish that a reclaimed writer cannot still mutate checkpoints. It is not an
automatic task and CAS is not a checkpoint write fence. A candidate whose
fresh re-read exposes no usable ETag is skipped rather than reset unsafely. A reset **revokes the
previous owner's token** atomically with the new status, so a worker that comes
back after the sweep cannot overwrite the recovery status or publish stale
`values` through a late release, and its renewal fails. It does not stop that
worker's graph. This operation does
**not** break Blob marker leases; use the separate Blob recovery procedure
above. See [maintenance_timer](../examples/maintenance_timer/) and the
[README run-lock contract](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/README.md#run-lock-semantics).

### Upgrade and deployment caveats

**Upgrading to 0.13.0.** The release has three breaking changes. Each fails loudly
(an HTTP 400 or a startup `RuntimeError`) instead of changing behavior silently:
client `config` is restricted on classic native routes (#740) and on true-stream
routes (#770), and `platform_compat=True` with a scale-out guard now requires a
shared thread store (#742, see the guards above). Read
[Adapter Reference, Upgrading](adapter-reference.md#upgrading) before deploying it;
it also lists the behavior changes to check.

The 0.13 evaluation retained automatic bounded Blob lease renewal; do not
migrate to fixed leases on the assumption that HTTP timeouts stop a graph.
When adding workers or a second surface, configure shared storage/locks before
admitting writes and set both guards when Platform storage is used. For Table
JSON chunking, upgrade all readers before writers: older versions cannot read
chunked entities. Do not change lock container, prefix or graph/thread naming
mid-rollout while old writers remain active.


## Storage Configuration

### Azure Blob checkpointer

Install optional dependency:

```bash
pip install azure-functions-langgraph[azure-blob]
```

Configure with connection string from environment and construct a container client:

```python
import os

from azure.storage.blob import BlobServiceClient
from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver

conn = os.environ["AZURE_STORAGE_CONNECTION_STRING"]
service = BlobServiceClient.from_connection_string(conn)
container = service.get_container_client("langgraph-checkpoints")

checkpointer = AzureBlobCheckpointSaver(container_client=container)
```

Use `langgraph-checkpoints` as the default production container name unless you have environment-specific naming requirements.

If you already manage Azure clients elsewhere, pass a prepared container client directly.

### Azure Table thread store

Install optional dependency:

```bash
pip install azure-functions-langgraph[azure-table]
```

Configure with connection string and table name:

```python
import os

from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore

conn = os.environ["AZURE_STORAGE_CONNECTION_STRING"]
thread_store = AzureTableThreadStore.from_connection_string(
    connection_string=conn,
    table_name="langgraphthreads",
)
```

Use `langgraphthreads` as the default production table name unless you need a custom naming scheme.

### Checkpoint retention

`AzureBlobCheckpointSaver` lists checkpoints via blob prefix scans, so per-thread cost grows with the number of stored checkpoints. For long-lived threads, schedule a Timer-triggered Function to prune old checkpoints:

```python
import os

import azure.functions as func
from azure.storage.blob import ContainerClient

from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver
from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore

retention_app = func.FunctionApp()


@retention_app.schedule(
    schedule="0 0 3 * * *",
    arg_name="timer",
    run_on_startup=False,
    use_monitor=True,
)
def prune_checkpoints(timer: func.TimerRequest) -> None:
    del timer
    container = ContainerClient.from_connection_string(
        os.environ["AZURE_STORAGE_CONNECTION_STRING"],
        "langgraph-checkpoints",
    )
    saver = AzureBlobCheckpointSaver(container_client=container)

    threads = AzureTableThreadStore.from_connection_string(
        os.environ["AZURE_STORAGE_CONNECTION_STRING"],
        table_name="langgraphthreads",
    )
    for thread in threads.search(limit=10_000):
        saver.delete_old_checkpoints(thread.thread_id, keep_last=50)
```

Both helpers only delete checkpoint marker, metadata, and write blobs. They intentionally preserve channel value blobs (under `values/`) and the `latest.json` pointer so retained checkpoints remain fully usable.

> **Note** — `delete_old_checkpoints` / `delete_checkpoints_before` are safe but **not exhaustive**. Channel value blobs that were referenced *only* by the now-deleted checkpoints become orphaned and are not removed. For long-running threads with frequent checkpointing, those orphans can dominate the storage footprint over time. Run `collect_orphaned_values()` (below) on a schedule as the second step.

#### Latest checkpoint crash recovery

Each `put()` / native `aput()` persists a versioned dirty `latest.json` **before**
uploading values or metadata, then commits `checkpoint.bin`, and finally
publishes a clean monotonic pointer. If dirty-intent persistence fails, no new
checkpoint data is uploaded. Failure before the marker leaves the prior state
visible; hint failure or process exit after the marker leaves the new committed
state discoverable by a fresh saver. A failed `put()` therefore does **not**
imply rollback: reconcile committed state before retrying non-idempotent work.
Explicit checkpoint-ID reads and history ordering are unchanged.

Healthy version-1 clean hints load directly without listing checkpoint history
(pending-write listing still occurs). Dirty, missing, invalid, dangling and
legacy unversioned hints require a marker-prefix scan, whose cost grows with
history. Readers do not clear dirty intent because a paused writer may still
commit; the next successful write reconciles and republishes clean. Until then,
recovery reads continue scanning and orphan GC skips the namespace. Drain old
writers before upgrading: legacy writers do not publish dirty intent, so mixed
versions cannot guarantee this recovery contract.

This corrects crash/interrupted-publication visibility under the existing
single-writer assumption, not arbitrary external rollback of a valid clean hint
or multi-writer fencing. No reproduced cloud incident is claimed; deterministic
fault-injection and Azurite checks are distinct from real-Azure certification.

#### Garbage-collecting orphaned channel values

After pruning checkpoints, `collect_orphaned_values()` walks the surviving checkpoints, builds the set of `(channel, version)` pairs they reference, and removes any `values/` blob outside that set. Default is **dry-run** so you can audit first:

```python
audit = saver.collect_orphaned_values(thread_id="conversation-1")
print(audit.would_delete)

result = saver.collect_orphaned_values(thread_id="conversation-1", dry_run=False)
print(f"Deleted {len(result.deleted)} orphaned value blobs")
```

The helper is concurrency-safe by two complementary mechanisms: a recent-write grace period (default `grace_period_seconds=300`) defers deletion of any value blob whose `last_modified` is within the window — protecting the gap between a value blob upload and the corresponding `latest.json` finalization — and a per-orphan re-scan immediately before each delete preserves any older value blob that a newly finalized checkpoint started referencing after the snapshot.

The helper **fails closed** per namespace: if `latest.json` is dirty, legacy, missing or invalid, or any surviving checkpoint blob is unreadable / fails deserialization, the namespace is skipped (recorded in `result.skipped_namespaces`) so uncertain publication or an unavailable store cannot trigger destructive deletion. Publication trust is rechecked before each orphan deletion; coordinate maintenance with writers and retain the grace period, since this is not an atomic multi-writer fence.

If you want absolute cutoffs instead of "keep N", use `delete_checkpoints_before(thread_id, before_checkpoint_id=...)`. Checkpoint ids are lexicographically sortable, so `before_checkpoint_id` can be the id of any boundary checkpoint your application picks (e.g. the last successful production checkpoint of a previous day).

#### Operational guidance for orphan GC

The per-orphan re-scan ensures correctness but has **O(orphans × surviving_checkpoints)** blob-list cost. For namespaces with thousands of orphans, this translates to significant Azure Storage transactions.

**Recommended cadence:**

| Thread profile | Retention + GC frequency | Notes |
|---|---|---|
| Short-lived (< 100 checkpoints) | Weekly or on-demand | Low orphan count; cost negligible |
| Long-lived (1,000+ checkpoints) | Daily, off-peak hours | Prune first (`delete_old_checkpoints`), then GC |
| High-throughput (many concurrent threads) | Nightly Timer trigger | Batch across threads; respect `grace_period_seconds` |

**Best practices:**

1. **Always dry-run first**: `collect_orphaned_values(thread_id, dry_run=True)` — inspect `result.candidates` count before committing.
2. **Prune checkpoints before GC**: Fewer surviving checkpoints = cheaper re-scan per orphan.
3. **Keep `grace_period_seconds` ≥ 300**: Protects against race with in-flight checkpoint writes.
4. **Monitor `result.skipped_namespaces`**: Non-empty means something is wrong with checkpoint blobs — investigate before retrying.
5. **Budget estimate**: Each orphan candidate triggers 1 list operation + 1 delete (if confirmed). At ~$0.004/10,000 transactions, a namespace with 10,000 orphans costs ~$0.008 per GC run.

### Connection string security

Do not hardcode storage secrets in source code or deployment artifacts.

Use one of these patterns:

- App Settings with Key Vault references
- Managed identity with Azure SDK identity-based auth
- Secret rotation policy with zero-downtime rollout

⚠️ Treat `AZURE_STORAGE_CONNECTION_STRING` as a high-value credential.

### Postgres checkpointer

The `create_postgres_checkpointer` helper opens a **single `psycopg` connection** for the lifetime of the worker process. This is intentional for Azure Functions' single-threaded, event-driven model, but production deployments must account for connection reliability and pooling at the infrastructure layer.

#### PgBouncer (recommended)

Azure Database for PostgreSQL Flexible Server exposes a built-in [PgBouncer](https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/concepts-pgbouncer) on port 6432. Enable it in the Azure Portal under **Server parameters → pgbouncer.enabled**.

When PgBouncer is in **transaction pooling** mode, disable prepared statements:

```python
from azure_functions_langgraph.checkpointers.postgres import create_postgres_checkpointer

checkpointer = create_postgres_checkpointer(
    conn_string=os.environ["LANGGRAPH_POSTGRES_CONNECTION_STRING"],
    prepare_threshold=None,  # required for transaction-pooling PgBouncer
)
```

| PgBouncer Mode | `prepare_threshold` | Notes |
|---|---|---|
| Transaction pooling | `None` | Prepared statements not preserved across server reassignment |
| Session pooling | `0` (default) | Safe — connection affinity maintained |
| Disabled (direct) | `0` (default) | No proxy overhead |

#### Connection resilience

psycopg does **not** auto-reconnect on transient failures (network blip, Azure maintenance, failover). The worker process will crash on the next checkpoint write, and Azure Functions will restart it — which triggers a cold start and a fresh connection.

For most Consumption/Premium plan deployments this is acceptable because:

1. Cold starts are infrequent (minutes apart).
2. `create_postgres_checkpointer(setup=True)` re-runs migrations idempotently on restart.
3. Azure Functions' built-in retry and scale-out mask brief unavailability.

If you need **in-process reconnect** without a full cold start (e.g. Dedicated plan with long-lived workers), wrap with a retry at the application layer:

```python
import os
import functools
from azure_functions_langgraph.checkpointers.postgres import create_postgres_checkpointer

_checkpointer = None


def get_checkpointer():
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = create_postgres_checkpointer(
            conn_string=os.environ["LANGGRAPH_POSTGRES_CONNECTION_STRING"],
        )
    return _checkpointer
```

If the connection is lost, the next invoke will fail, the Functions runtime logs the error, and a subsequent cold start re-establishes the connection. For tighter control, consider a health-check Timer trigger that validates the connection and forces a restart via `sys.exit(1)` when stale.

#### Connection pool (when to consider)

The built-in helper uses a single connection. This is sufficient when:

- Each function invocation is short-lived (< 30 s).
- The plan is Consumption or Premium (short worker lifetime, auto-scale handles throughput).
- PgBouncer handles multiplexing at the infrastructure layer.

A true application-side connection pool (`psycopg_pool.ConnectionPool`) is rarely needed because Azure Functions' concurrency model routes one invocation at a time per worker. If you are on a Dedicated (App Service) plan with `FUNCTIONS_WORKER_PROCESS_COUNT > 1`, consider a pool — but first verify PgBouncer alone isn't sufficient.

#### Azure-specific timeouts

Set these App Settings to avoid silent connection drops:

| Setting | Recommended | Why |
|---|---|---|
| `PGCONNECT_TIMEOUT` | `10` | Fail fast on unreachable DB during cold start |
| `PGOPTIONS` | `-c statement_timeout=30000` | Kill runaway queries (30 s) |
| `WEBSITE_TCP_KEEPALIVE` | `1` | Enable TCP keepalive on Azure networking layer |

For Azure Database for PostgreSQL Flexible Server, also ensure:

- **SSL mode**: `require` (default; never disable in production).
- **Firewall**: Allow the Function App's outbound IPs or use VNet integration + private endpoint.
- **Connection limit**: Flexible Server defaults to `max_connections = 50-100` depending on SKU. With PgBouncer, a single Functions worker needs only 1 backend connection.


## Sources

- [Azure Functions Python developer reference](https://learn.microsoft.com/en-us/azure/azure-functions/functions-reference-python)
- [Azure Functions host.json reference](https://learn.microsoft.com/en-us/azure/azure-functions/functions-host-json)
- [Azure Functions authentication and authorization](https://learn.microsoft.com/en-us/azure/azure-functions/security-concepts)
- [Azure Blob Storage documentation](https://learn.microsoft.com/en-us/azure/storage/blobs/)
- [Azure Table Storage documentation](https://learn.microsoft.com/en-us/azure/storage/tables/)
- [Azure Functions scale and hosting](https://learn.microsoft.com/en-us/azure/azure-functions/functions-scale)
- [Azure Database for PostgreSQL Flexible Server PgBouncer](https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/concepts-pgbouncer)
- [psycopg 3 documentation](https://www.psycopg.org/psycopg3/docs/)

## See Also

- [DESIGN.md](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md) — Key design decisions and constraints
- COMPATIBILITY.md — SDK version compatibility policy
- [azure-functions-logging-python](https://github.com/yeongseon/azure-functions-logging-python) — Structured logging
- [azure-functions-doctor-python](https://github.com/yeongseon/azure-functions-doctor-python) — Pre-deploy diagnostics
- [azure-functions-openapi-python](https://github.com/yeongseon/azure-functions-openapi-python) — API documentation
- [azure-functions-validation-python](https://github.com/yeongseon/azure-functions-validation-python) — Request/response validation
