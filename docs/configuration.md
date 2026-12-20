# Configuration

## Choose an optional capability

These are distinct transport/state/lifecycle choices, not interchangeable execution modes.

| Need | Configuration | Transport or lifecycle difference |
| --- | --- | --- |
| Streaming | Classic `LangGraphApp` `/stream`, or experimental `StreamingLangGraphApp` (`streaming` extra) | Classic SSE is buffered until completion; true streaming flushes frames incrementally over app-wide ASGI and cannot share an app with classic routes. See [streaming behavior](adapter-reference.md#streaming-behavior). |
| Persistence | `builder.compile(checkpointer=...)`, then request `config.configurable.thread_id` | Persists graph state across requests, not a new HTTP transport or background-run lifecycle. In-memory state is not distributed persistence. See [checkpointer configuration](#checkpointer-configuration) and [topology validation](#topology-validation). |
| Long-running async runs | Experimental `LangGraphApp(async_runs="durable")` (`durable` extra) | Returns `202`/`run_id` for polling/cancellation; graph execution is a Durable activity, not a streamed HTTP response. Activity timeouts still apply; termination does not stop an already-running activity, and Durable history does not replace graph checkpoints. See [Durable lifecycle](production-guide.md#async-runs-via-durable-functions-experimental) and [cancellation limits](production-guide.md#cancellation-of-durable-runs). |

Native stream request options are described in [multiple modes and subgraphs](usage.md#multiple-modes-and-subgraphs).
Per-registration `native_json=True` applies to invoke **and stream** input. Stream
accepts explicit `command.resume` under either registration mode, using invoke's
thread, enabled-checkpointer and authorization requirements. With native JSON,
explicit null remains distinct from an absent input key and ASGI SSE preserves
JSON scalars/lists/null. Default legacy scalar output wrappers remain unchanged.
See [stream input migration](usage.md#stream-input-and-resume-migration).
`stream_mode` defaults to `"values"` and accepts a nonempty list of installed
LangGraph modes. `subgraphs` is optional and strictly boolean when non-null;
omission does not add a keyword to custom graph calls. No registration flag or
Platform compatibility is required. The verified 1.0.0 floor supports seven
modes without an explicit output version; 1.2.25 also supports `tools` and version 1/2
selection. Buffer/event limits, authorization and thread-lock configuration are
unchanged.

## LangGraphApp options

### `context_factory` (per registration)

`register(..., context_factory=None)` is an optional keyword-only setting on
`LangGraphApp` and `StreamingLangGraphApp`, not an app constructor option. It
applies only to native invoke/stream. With no factory the adapter omits the
`context` keyword entirely, retaining protocol-based graphs and existing defaults.
An explicitly returned `None` is forwarded as `context=None`.

The factory is called once after request/config validation, RUN authorization and
version negotiation, but before locks or graph execution. A request subsequently
rejected for lock contention has already resolved its context. Rejected admission
or authorization never invokes it. A true-streaming response resolves it before
the deferred response is created, not per event or retry.
This qualifies the issue's proposed “never run for rejected requests”: it means
pre-factory admission rejections, not a later 409, lock-backend failure or response
cancellation. The pre-lock order follows DESIGN.md and avoids running application
callbacks while holding a checkpoint lock; factory code must not acquire that
same lock or assume exclusive thread ownership.

| Condition | Native response before execution |
| --- | --- |
| Selected `invoke`, `ainvoke`, `stream` or `astream` lacks an explicit keyword-capable `context` parameter, or its signature is unavailable | 422; factory not called |
| Factory invocation or awaited result raises an ordinary exception | 500 with static `Runtime context factory failed`; no exception text, traceback, or callback result sent to adapter logs/observers |
| Awaitable factory on classic sync route | 500; no new event loop or await; returned native or generator-based coroutine is closed; a returned asyncio Future/Task is cancelled and its exception consumed (on its owning loop for pending work) |

`**kwargs` alone is not evidence that context is supported: wrappers must declare
`context` explicitly and actually forward it. LangGraph **1.0.0** and **1.2.25**
were inspected and both expose the keyword on all four methods; there is no
blanket minimum-version rejection or dependency-floor change.

Factories own validation of any request data they use. Return typed dependencies
as-is; do not treat headers or a thread ID as verified identity. Synchronous
factories run inline and must be nonblocking on async routes. Dependencies used
by ASGI synchronous graphs must be worker-thread-safe. Prefer existing
application-managed dependencies: the adapter does not enter/close returned
resources or provide rollback for side effects. Do not mutate checkpoints or
provision per-run resources before lock admission. Async cancellation propagates.
Cancelling an already-running task is best effort, not rollback; factories must
not spawn detached work. Custom awaitables have no general cleanup protocol.
An already-failed Future/Task is consumed immediately. A pending Task on a
stopped or closed owning loop cannot be finalized without driving that loop;
the adapter does not do so. The application must resume/drain its owning loop
before closing it, or Python can still report a destroyed pending Task. Do not
return Tasks from synchronous factories, particularly from stopped loops.
A pending Future/Task bound to a different loop is also rejected on async
routes with the static factory-failure response; cancellation/consumption is
scheduled on its owning loop, with the same lifecycle limitation.

### Runtime context diagnostic boundary

The adapter guarantees that factory output is not written by the adapter into
HTTP bodies, adapter logs, observer events, or adapter-owned telemetry, and is
not persisted into checkpoints by the adapter. Upstream hands it to checkpointer
config at runtime (`config["configurable"]["__pregel_runtime"].context`).

Factory failures and context-bearing graph failures are replaced with static
adapter diagnostics. Cancellation remains cancellation, not an HTTP 500:
factory and ASGI graph cancellation are re-raised without the original message
and with exception-chain rendering suppressed. Lock-release failure warnings
during cancellation omit the backend exception; a release failure after normal
ASGI stream exhaustion is sanitized before propagating to the host.

This is an **adapter-output guarantee**, not an in-process secrecy boundary or a
full upstream payload filter. Three known cases fall outside what the adapter
can control:

1. **Client-selected stream modes:** Client-selected `tasks` and `debug` stream
   modes forward upstream task and debug payloads directly. These payloads
   include exception text raised by graph nodes. If a node puts a context value
   in its own exception message, upstream exposes it in those SSE data frames
   before the adapter's sanitized terminal error frame.
2. **Checkpointer error persistence:** When a node fails, its exception text is
   serialized by the checkpointer (for example, `InMemorySaver` serializing a
   pending `__error__` channel write).
3. **Observer and application exceptions:** Observers and application code that
   read the context from shared state (such as a `ContextVar`) and raise or log
   it are application responsibility. Start observers execute application code
   directly.

Guidance:
- Do not put secrets in the factory result or in exception messages of nodes.
- Put only non-secret typed dependencies in context.
- Keep credentials in clients the context refers to.

Python's suppressed `__context__` remains inspectable. The adapter cannot redact
exception text or logs emitted independently by third-party graph nodes, lock
backends, callbacks, checkpointers, serializers or host instrumentation (including
tools that inspect exception objects or traceback locals). It does not redact
successful graph outputs or application state. Configure application and host
diagnostics accordingly. Upstream saver visibility is a separate limitation below.

### Runtime context and checkpoints

The original acceptance proposal that context “never reaches checkpoint config”
is **not** the implemented guarantee: LangGraph itself puts it into the internal
runtime config handed to saver methods. Removing it would change upstream
behavior and violate the checkpointer-agnostic adapter contract. Treat the saver
as trusted application code, not a security isolation boundary.

The persistence guarantee is specific to what the adapter controls: runtime
context is not persisted into checkpoints by the adapter. Upstream passes the
runtime config to saver methods during execution, and checkpointers serialize
node error text if a node fails. For example, standard checkpointers like
`InMemorySaver` serialize a failed node's exception text into a pending
`__error__` channel write. Real compiled-graph tests cover successful checkpoint
state, filtered metadata, channel values, and pending writes:

- InMemory and Blob persist checkpoint state, filtered metadata, channel values
  and pending writes, not the full runtime config. If a node raises an
  exception containing context data, that exception text is serialized in
  pending writes by upstream.
- Postgres persists checkpoint JSONB, filtered metadata and typed channel/write
  blobs; reserved `__` config keys are excluded from metadata promotion.
- Cosmos persists the supplied checkpoint and metadata plus pending writes,
  not the whole config. It does not itself filter supplied metadata.
- Azure Table is a Platform thread-metadata store, **not a checkpoint saver**;
  native context factories do not use it.

This excludes automatic persistence by the adapter only. A graph node that
raises context text, a custom saver, serializer, callback or reducer that copies
context into persisted data is outside that guarantee. Follow the guidance
above: keep factory output credential-free, keep credentials in clients the
context refers to, and avoid placing context values into node exception messages.

See [existing-graph wiring and client migration](usage.md#server-owned-runtime-context).

The `LangGraphApp` constructor accepts the following parameters:

### `auth_level`

The Azure Functions authentication level for all registered routes. A graph can override it for its own native routes with `register(..., auth_level=...)`; Platform-compatible and Durable routes always use this app-level value, and a graph stricter than it is rejected when those routes are enabled (see [security](security.md#mixed-per-graph-auth-with-platform-or-durable-routes)).

```python
import azure.functions as func

from azure_functions_langgraph import LangGraphApp

# Default: FUNCTION (requires an Azure Functions key on every request)
app = LangGraphApp()

# Public / local-dev only — emits UserWarning
app = LangGraphApp(auth_level=func.AuthLevel.ANONYMOUS)

# Require admin (host master) key
app = LangGraphApp(auth_level=func.AuthLevel.ADMIN)
```

Available levels:

| Level | Description |
|-------|-------------|
| `ANONYMOUS` | No authentication (emits `UserWarning` when opted-in) |
| `FUNCTION` | Requires a function-specific API key (**default**) |
| `ADMIN` | Requires the master host key |

### Native endpoint auth levels

`LangGraphApp` adapts compiled graphs into native Azure Functions routes. Developers should
distinguish the adapter's route configuration from Azure Functions' actual runtime authorization
checks and from documentation schemas.

#### Minimal configuration

The supported public API allows setting an application-level default and overriding it on
specific native graphs:

```python
import azure.functions as func

from azure_functions_langgraph import LangGraphApp

# App-level default is FUNCTION; graph routes require an Azure Functions key when deployed
app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)

# Inherits app-level FUNCTION auth
app.register(graph=compiled_graph, name="agent")

# Optional: override auth_level for a specific public/demo graph (emits UserWarning)
app.register(graph=demo_graph, name="demo", auth_level=func.AuthLevel.ANONYMOUS)

func_app = app.function_app
```

#### Understanding the three security boundaries

| Boundary | Owned by | What it does | Does it enforce access? |
| --- | --- | --- | --- |
| **Route Trigger Auth (`auth_level`)** | Azure Functions Host | Checks incoming requests for valid function or master keys (`?code=<FUNCTION_KEY>`). | **Yes**, in deployed environments (host-level gate). |
| **Documentation Schemas / Metadata** | OpenAPI / Swagger (`get_app_metadata()`) | Documents routes, parameters, and declared security schemes for API consumers. | **No.** Documentation metadata is descriptive, not enforcing. |
| **Resource / Thread Authorization (`authorize=...`)** | Application Callback (`ThreadAuthorizer`) | Provides a hook to enforce caller identity, tenant isolation, and `thread_id` ownership; the application's callback implements those checks. | **Enforced by the application's callback logic** (the adapter invokes the hook on each run; setting a callback does not automatically establish ownership). |

> A function key is a shared secret for the Azure Functions app, **not per-user authorization**.
> It does not establish ownership of a LangGraph `thread_id`. See
> [security guidance](security.md#authentication-and-thread-ownership) for implementing user and
> tenant isolation.

#### Offline verification vs. Live host behavior

Understanding what happens locally versus in Azure avoids false assumptions:

- **What can be verified offline (with a fake graph):**
  - **Trigger binding metadata:** In Python tests, inspect `trigger.auth_level` on
    `app.function_app.get_functions()` to confirm that routes carry the expected
    `func.AuthLevel.FUNCTION` or `ANONYMOUS` setting.
  - **Application authorization:** Unit tests can verify `LangGraphApp(authorize=...)` rejecting
    unauthorized requests with HTTP `401` or `403` before graph execution.
  - **Local Core Tools (`func start`):** By default, Azure Functions Core Tools **does not enforce
    function keys locally**. A request sent to `http://localhost:7071/api/graphs/agent/invoke`
    without any key succeeds with `200 OK`. This is expected local runtime behavior, not an
    adapter defect or an indicator that the deployed route is unprotected.
  - **Host key denial with `func start --enableAuth`:** The flag turns on the host's full
    authentication pipeline locally. A request to a `FUNCTION`-level route without a key, or with
    an invalid one in `?code=` or the `x-functions-key` header, is then rejected by the host with
    `401`, while an `ANONYMOUS` route such as `/api/health` still answers `200`. No Azure
    subscription is needed.

- **What requires a live/deployed host to verify:**
  - **Key rotation and scope:** Distinction between function-level keys and host-level master
    (`ADMIN`) keys.
  - Never commit real function keys, connection strings, or cloud secrets in documentation or
    tests; use environment placeholders such as `$FUNCTION_KEY`.

#### Focused validation & Out-of-scope checks

- **Verified locally with:** In-memory trigger binding assertions (`tests/test_app.py` and
  `tests/test_auth_docs.py`), offline fake graph runs, and Core Tools 4.8.0 with and
  without `--enableAuth` (`200` without a key by default, `401` with `--enableAuth`).
- **Intentionally not run:** Live Azure provisioning, cloud key generation, and expansion of
  experimental Durable/Platform contracts.

### `max_request_body_bytes`

Maximum accepted HTTP request body size before graph execution. Defaults to
`1_048_576` bytes (1 MiB); oversized requests receive HTTP 413.

### `max_stream_response_bytes`

Buffered SSE data-frame byte cap for classic `LangGraphApp` stream routes.
Defaults to `1_048_576` bytes (1 MiB). When the next data frame would cross
the limit, the response ends with in-band `error` and `end` SSE events. The
cap covers data frames; exactly one bounded terminal error frame (its
`request_id` is at most 64 characters) plus the `end` frame form a fixed
allowance beyond the cap, so an execution failure near the limit is reported
as `stream processing failed` rather than masked as a buffer overflow.

### `max_input_depth`

Maximum nesting depth accepted in the request's input and configuration values.
Defaults to `32`; deeper input is rejected before graph execution.

### `max_input_nodes`

Maximum number of mapping keys and sequence elements traversed across the
request's input and configuration values. Defaults to `10_000`; larger input is
rejected before graph execution.

### `max_platform_result_limit`

Maximum caller-supplied `limit` for Platform-compatible assistant search,
thread search, and thread history requests. Defaults to `100`. Omitted request
limits keep their existing default of `10`; values above the configured maximum
receive a structured HTTP 422 response.

```python
app = LangGraphApp(
    max_request_body_bytes=2 * 1024 * 1024,
    max_stream_response_bytes=4 * 1024 * 1024,
    max_input_depth=48,
    max_input_nodes=20_000,
    max_platform_result_limit=100,
)
```

## Graph registration

`LangGraphApp.register()` accepts the following parameters. Parameters from
`request_model` onward are keyword-only.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `graph` | `Any` satisfying `InvocableGraph` or `AsyncInvocableGraph` | Required | A compiled graph or an object with `invoke()` or `ainvoke()`; see the native/Platform distinction below |
| `name` | `str` | Required | Unique name used in URL routes (`/api/graphs/{name}/invoke`) |
| `description` | `str` or `None` | `None` | Human-readable description shown in `/api/health/details` |
| `stream` | `bool` | `True` | Register the native buffered stream endpoint; execution requires the corresponding graph streaming method |
| `auth_level` | `func.AuthLevel` or `None` | `None` | Override the app's auth level for this graph's native endpoints; `None` inherits the app setting |
| `request_model` | Pydantic model class or `None` | `None` | Request metadata for OpenAPI/bridge discovery; does not replace runtime request validation |
| `response_model` | Pydantic model class or `None` | `None` | Response metadata for OpenAPI/bridge discovery; does not validate graph results |
| `async_mode` | `bool` | `False` | Use native async graph methods; requires `ainvoke()` |
| `allowed_configurable_keys` | `frozenset[str]` | `frozenset()` | Additional client-selectable keys under `config.configurable`; see [configuration admission](#native-client-configuration-admission) |
| `native_json` | `bool` | `False` | Accept finite JSON scalar/list/null input and preserve JSON output/state values; see [native JSON](usage.md#native-json-inputs-and-outputs) |
| `context_factory` | Callable or `None` | `None` | Resolve server-owned runtime context for native invoke/stream; see [factory lifecycle and errors](#context_factory-per-registration) |

Native routes accept graphs with only `ainvoke()` and serve them asynchronously
even when `async_mode=False`. For graphs exposing both sync and async methods,
`async_mode=True` selects `ainvoke()`/`astream()`. The experimental
`platform_compat=True` surface always uses synchronous `invoke()`/`stream()` and
rejects an async-only graph at registration. A graph without a compatible stream
method can still be registered; its stream endpoint returns 501. Use
`stream=False` to omit that native endpoint.

```python
app = LangGraphApp()

# Basic registration
app.register(graph=compiled_graph, name="my_agent")

# With description
app.register(
    graph=compiled_graph,
    name="my_agent",
    description="Customer support agent with RAG",
)
```

### Multiple graphs

You can register multiple graphs on a single `LangGraphApp`:

```python
app = LangGraphApp()
app.register(graph=support_graph, name="support")
app.register(graph=sales_graph, name="sales")
app.register(graph=triage_graph, name="triage")

func_app = app.function_app
```

This creates endpoints for all three:

- `POST /api/graphs/support/invoke`
- `POST /api/graphs/support/stream`
- `POST /api/graphs/sales/invoke`
- `POST /api/graphs/sales/stream`
- `POST /api/graphs/triage/invoke`
- `POST /api/graphs/triage/stream`
- `GET /api/health` (liveness probe; `GET /api/health/details` for the graph inventory, protected by default)

## Checkpointer configuration

### Native client configuration admission

Both `LangGraphApp` and `StreamingLangGraphApp` accept only
`config.configurable`, with `thread_id` as the sole default client-selectable key.
Unapproved keys return sanitized HTTP 400 before locking or graph/observer start.
Explicitly expose safe application fields with the keyword-only registration option:

```python
app.register(compiled_graph, "agent", allowed_configurable_keys={"locale"})
```

The registration snapshots these names as a `frozenset`. Internal `__*` names
remain forbidden even if listed, and the option never permits top-level controls
such as `recursion_limit` or `callbacks`. Bind trusted execution defaults on the
server, for example with `graph.with_config(...)`.

**Breaking true-stream migration:** formerly accepted arbitrary configuration on
`StreamingLangGraphApp` is now rejected, matching the classic native policy.
Move execution controls to trusted server configuration and explicitly allow
only application keys whose values untrusted clients may safely choose.
Opting in to configurable `checkpoint_id`/`checkpoint_ns` grants checkpoint
selection; enforce ownership with an application policy, using the optional
[streaming authorizer](security.md#true-stream-authorization) on the ASGI transport.
An allow-list is not authentication. Platform,
Durable and Service Bus policies are unchanged.

**Classic migration (0.13.0):** `LangGraphApp` applied the same policy to its
classic native routes in 0.13.0 (#740). Upgrading from 0.12.2 therefore also
changes behavior for clients that sent other `config` content; see
[Upgrading to 0.13.0](adapter-reference.md#upgrading).

Checkpointers are configured on the LangGraph side, not in `LangGraphApp`. The library passes admitted `config` through to the graph:

```python
from langgraph.checkpoint.memory import InMemorySaver

checkpointer = InMemorySaver()
graph = builder.compile(checkpointer=checkpointer)

app = LangGraphApp()
app.register(graph=graph, name="stateful_agent")
```

Then pass `thread_id` in requests:

```json
{
    "input": {"messages": [{"role": "human", "content": "Hello"}]},
    "config": {
        "configurable": {"thread_id": "user-session-123"}
    }
}
```

The detailed health endpoint (`GET /api/health/details`, protected by default) reports whether each graph has a checkpointer:

```json
{
    "status": "ok",
    "graphs": [
        {"name": "stateful_agent", "description": null, "has_checkpointer": true}
    ]
}
```

## Topology validation

When `app.function_app` is built, the final configuration (constructor arguments,
registrations, thread store, thread lock, checkpointers and environment) is
validated once, before any route exists. Unsafe combinations raise; combinations
whose scale-out cannot be proven only warn. Valid local setups and stateless apps
build without findings. No constructor parameter changed.

| Environment variable | Value | Effect |
| --- | --- | --- |
| `AZFUNC_LANGGRAPH_LOCK_BACKEND` | `distributed` (any value except `inprocess`) | Declares multiple writers: rejects the default `InProcessThreadLock`, an in-memory Platform store and `InMemorySaver` checkpointers |
| `AZFUNC_LANGGRAPH_THREAD_STORE` | `distributed` (any value except `inmemory`) | Declares a distributed Platform store: rejects the in-memory store and `InMemorySaver` checkpointers |
| `AZFUNC_LANGGRAPH_LOCK_BACKEND` | `inprocess` | Explicit single-writer assertion; silences the hosted-only warnings for in-process locks and checkpointers |
| `AZFUNC_LANGGRAPH_THREAD_STORE` | `inmemory` | Explicit single-instance assertion for the Platform store (same warning suppression) |
| unset | | Local development: nothing is rejected |

The full rule list, the reason Azure host detection only produces warnings, and
the executable truth table are in
[Production Guide: Topology validation](production-guide.md#topology-validation-880).

## Azure Functions host configuration

The package works with the standard Azure Functions `host.json`:

```json
{
    "version": "2.0",
    "extensionBundle": {
        "id": "Microsoft.Azure.Functions.ExtensionBundle",
        "version": "[4.*, 5.0.0)"
    }
}
```

No special configuration is required in `host.json` for this package.
