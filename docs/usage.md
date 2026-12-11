---
description: Use native LangGraph HTTP invoke, buffered stream and state endpoints, including request formats, interrupt resume, runtime context and errors.
---

# Usage Guide

This guide covers all endpoints, request/response formats, and error handling.
Runtime context and existing-app composition detail follows the endpoint sections, under [Server-owned runtime context](#server-owned-runtime-context) and [Existing-app composition](#existing-app-composition-experimental).

## Endpoints overview

When you register a graph named `my_agent`, the following endpoints are created:

| Method | Route | Description |
|--------|-------|-------------|
| `POST` | `/api/graphs/my_agent/invoke` | Synchronous graph invocation |
| `POST` | `/api/graphs/my_agent/stream` | Buffered SSE streaming |
| `GET` | `/api/graphs/my_agent/threads/{thread_id}/state` | Thread state inspection |
| `GET` | `/api/health` | Anonymous liveness probe (`{"status": "ok"}`) |
| `GET` | `/api/health/details` | Registered-graph inventory (protected by default) |

## Invoke endpoint

### Native JSON inputs and outputs

Register an official Functional API `@entrypoint` directly with
`app.register(workflow, "workflow", native_json=True)`. The default is `False`:
dictionary-only input, legacy non-dictionary output wrapping and state coercion
remain unchanged for existing registrations.

The opt-in accepts scalar, list, object, `null`, `false` and `0` inputs without
truthiness coercion. Non-finite numbers (`NaN` and positive/negative infinity),
including nested values, are not JSON input and are rejected before graph execution:
400 when the Functions JSON decoder rejects them, otherwise 422 during validation.
For a workflow doubling its argument, `{"input":3}` returns
`{"output":6}`. State inspection preserves `{"values":6,"next":[],"metadata":...}`.
Use the required thread config when the workflow has a checkpointer.
`{"input":null,"config":{"configurable":{"thread_id":"workflow-1"}}}` passes
`None` to LangGraph to continue the latest checkpoint. A completed workflow can
return its saved result without re-executing tasks. Historical replay is different:
it needs a selected `checkpoint_id` and explicit registration allowlisting via
`allowed_configurable_keys=frozenset({"checkpoint_id"})`; the Functional API
handler probe does not verify historical replay.

Exactly one **key** must be supplied: an empty body object or both `input` and
`command` return sanitized 422 errors, even when either value is null. The legacy
null-alternative tolerance described below applies only with `native_json=False`.
When serializing a Pydantic envelope use `model_dump(exclude_unset=True)` (or
`model_dump_json(exclude_unset=True)`), not `exclude_none`, so explicit null survives
and absent alternatives remain absent. Resume commands, structured interrupts and
v2 GraphOutput retain their existing shape. Config admission, authorization,
thread locks and request/structure limits are shared with the default path.

Both apps support the opt-in for sync/async invoke and stream. Only classic
`LangGraphApp` exposes state inspection. Stream input uses exactly the same
admission and decoder as invoke; explicit null is forwarded without coercion.
OpenAPI uses exclusive `oneOf` branches requiring each key and forbidding the
other. Optional custom request/response models still describe the inner payload
with component references; typed invoke envelopes also accept explicit null for
continuation. Custom graph models remain metadata-only at the route boundary.
This is additive opt-in
behavior, not a migration of existing clients or the default OpenAPI schema.

### Resuming interrupts

The native `/invoke` and `/stream` bodies require exactly one of `input` (a JSON
object by default) or `command`. This applies to sync/async `LangGraphApp` and
`StreamingLangGraphApp`. With `native_json=True`, input may be any finite JSON
value, including explicit null, and the stricter key-presence rule above applies.

After a checkpointed graph pauses at `interrupt()`, answer it on the **same thread**:

```json
{
  "command": {"resume": false},
  "config": {"configurable": {"thread_id": "conversation-1"}}
}
```

The adapter passes `Command(resume=False)` to LangGraph. `command` may contain only
`resume`, whose value must be non-null JSON: `false`, `0`, strings, lists and
objects are accepted without boolean coercion. The graph decides their meaning.
`{"input":{"resume":true}}` remains ordinary state, not a command. A null
alternative (`command: null` beside valid `input`, or `input: null` beside a
valid `command`) is treated as absent for model serialization compatibility.
Both non-null alternatives are rejected. Resuming
restarts the interrupted node from its beginning; make preceding effects safe
to repeat. Thread IDs select checkpoints, not authenticated ownership.

Missing/both envelope fields, malformed/null input or command, missing/null resume,
extra command keys, a missing thread ID for a command, or a graph without a
checkpointer return sanitized HTTP 422 errors. Existing malformed config/thread
validation (400), body limits (413), depth/node limits (400, including resume
payloads), and lock conflicts (409) are unchanged.

Paused runs remain HTTP 200 inside `output`. Each interrupt is encoded as
`{"value": <JSON value>, "id": "<interrupt ID>"}`, under `output.__interrupt__`
for default/v1 output and `output.interrupts` for `version: "v2"` (LangGraph 1.1+).
Persist this structure rather than parsing Python `Interrupt(...)` strings.
This adds a request form without changing dictionary input semantics; clients
consuming the former interrupt string fallback must migrate to the structured
value/id representation. OpenAPI describes mutually exclusive input/command
branches for both generic and custom graph input schemas.

### Request

```
POST /api/graphs/{name}/invoke
Content-Type: application/json
```

```json
{
    "input": {
        "messages": [{"role": "human", "content": "Hello!"}]
    },
    "config": {
        "configurable": {"thread_id": "conversation-1"}
    }
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `input` | `dict` | `input` OR `command` | Ordinary graph state; supply exactly one non-null alternative |
| `command` | `{"resume": JSON value}` | `input` OR `command` | Resume an interrupt; `resume` cannot be null and no other command keys are accepted |
| `config` | `dict` or `null` | For `command` | Resume requires `config.configurable.thread_id` and a graph with checkpointing enabled |
| `version` | `"v1"` or `"v2"` | No | Select the upstream output envelope; v2 requires LangGraph support |

### Response

```json
{
    "output": {
        "messages": [
            {"role": "human", "content": "Hello!"},
            {"role": "assistant", "content": "Hi there!"}
        ]
    }
}
```

The `output` field contains the full graph output state.

### Resume migration

This is a breaking Native HTTP output and public Python typing change:

- Classic v1 invoke interrupt entries are now objects with `value` and `id`, not
  string representations. Read `output["__interrupt__"][0]["value"]` and
  `["id"]` for v1, or `output["interrupts"][0]` for v2. This also applies to
  the shape emitted by classic v2 and `StreamingLangGraphApp`'s invoke route.
  Those routes already emitted objects, but now normalize them to exactly `value`
  and `id`; on newer LangGraph releases they previously also included
  `response_schema`. Consumers of either route must
  no longer rely on that extra field. Stream routes and Durable activity results
   retain their separate serialization; stream interrupts preserve all upstream
   fields, including `response_schema` when present.
- `InvokeRequest.input` is now annotated `dict[str, Any] | None`. Python consumers
  must check `request.input is not None` before indexing it; command-only requests
  have no input dictionary. Existing dictionary-only HTTP requests remain valid.
- Top-level `command` is reserved for `{"resume": ...}`. Keep ordinary state keys
  inside `input`; `input: {"resume": true}` is still ordinary state, not a resume.
- Resume with the original thread ID and checkpointer. Oversized nested resume
  values receive HTTP 400 before recursive type validation; other malformed
  command envelopes receive sanitized HTTP 422 errors.

## Stream endpoint

### Request

```
POST /api/graphs/{name}/stream
Content-Type: application/json
```

```json
{
    "input": {
        "messages": [{"role": "human", "content": "Hello!"}]
    },
    "config": {
        "configurable": {"thread_id": "conversation-1"}
    },
    "stream_mode": "values"
}
```

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `input` | `dict`, or any JSON with `native_json=True` | `input` OR `command` | — | Same admission as invoke, including explicit null in native JSON mode |
| `command` | `{"resume": JSON value}` | `input` OR `command` | — | Non-null answer or ID-to-answer map; no update/goto/graph keys; requires enabled checkpointing and a validated authorized thread |
| `config` | `dict` or `null` | No | `null` | LangGraph config |
| `stream_mode` | `str` or nonempty `list[str]` | No | `"values"` | Modes supported by the installed LangGraph; list form is preserved, including a one-element list |
| `subgraphs` | `bool` or `null` | No | `null` | Include subgraph events when true; omitted/null does not pass a keyword; explicit false is forwarded |
| `version` | `"v1"`, `"v2"` or `null` | No | `null` | Select an upstream output envelope on a capable graph; omission keeps upstream defaults |

### Multiple modes and subgraphs

Both native transports accept, for example:

```json
{"input":{"messages":[{"role":"user","content":"Hello"}]},"stream_mode":["updates","custom","messages"],"subgraphs":true}
```

The mode list is passed unchanged, without sorting, deduplication or fallback.
On LangGraph **1.0.0**, supported modes are `values`, `updates`, `checkpoints`,
`tasks`, `debug`, `messages` and `custom`. On **1.2.25**, `tools` is additionally
supported. Validation and generated list schemas use the installed upstream
`StreamMode`, not a union of modes from different versions. On 1.0.0, omitted
`version` and explicit `"v1"` both use the upstream default without forwarding a
version keyword; explicit `"v2"` is rejected rather than silently swallowed by
deprecated `**kwargs`. Unknown modes on upstream graphs,
empty/malformed lists, nonboolean `subgraphs`, and unsupported method capabilities
return HTTP 422 before graph execution or lock acquisition.

Protocol-based custom graphs retain legacy string modes and receive no new keyword
when `subgraphs` is absent/null. Explicit `subgraphs` requires a keyword-capable
parameter on the actual selected callable, not merely its `__wrapped__` signature.
List mode requires an explicit keyword-capable `stream_mode` parameter; a catch-all
`**kwargs` alone or a scalar-only annotation (`str`, `StreamMode`, or their
optional/`Annotated` forms) is insufficient.
Unannotated or ambiguous custom methods explicitly accepting `stream_mode` are responsible
for implementing its semantics; execution errors use the existing SSE error path.
No arbitrary request fields are forwarded as execution kwargs.

For v1, multi-mode events become `[mode, payload]`; with subgraphs they become
`[namespace, mode, payload]`. Single-mode subgraph events are `[namespace, payload]`.
Namespace tuples become arrays without removing parent/child identity. Message
chunks retain `message_to_dict` structure and metadata. V2 preserves the emitted
`type`, `ns`, `data` and, where present, `interrupts` fields; it does not add
`interrupts` to events that lack it. Event ordering and SSE `data`/`end`/`error`
framing are unchanged. Observer mode metadata stays a string for single mode and
an immutable tuple of distinct requested modes for lists, never event payloads.

#### Stream migration

Python callers reading `StreamRequest.stream_mode` must now narrow string versus
list before using string methods. Default/single-mode dictionary frames remain
unchanged. True-streaming `messages` tuples now arrive as JSON arrays rather than
`{"data":"<Python repr>"}`; consume the message/metadata pair directly.
Native stream `Interrupt` entries now retain object fields instead of Python
strings, including upstream `response_schema` when present. Decode fields rather
than parsing repr strings. Prompt **values** have these precise encoding limits:

- Finite JSON scalars, dictionaries and lists retain their values; tuples become
  arrays. Nested LangChain messages use `message_to_dict`; Pydantic models use
  their JSON-mode serialization.
- Interrupt prompt dataclasses (including those nested in dictionaries/lists)
  become field objects with `native_json=True` or the existing version 2/list/subgraph
  opt-in: `Tag(n=4)` becomes `{"n":4}`. Legacy single-mode v1 retains repr strings,
  including custom repr behavior. Message and Pydantic leaves retain their existing
  serializers. Full field serialization includes `repr=False` fields;
  do not put secrets in prompts intended for those opted-in clients.
- V2, list-mode and `subgraphs: true` output encode plain dataclasses recursively
  as field objects, including prompts and state. Other opaque custom objects
  still use `str`; non-finite floats produce the existing SSE encoding error.

Single-mode v1 message metadata uses the same codec in both transports: tuple
framing alone does not opt ordinary nested dataclasses into field-object encoding.
Legacy ASGI scalar wrappers and custom single-mode non-message list wrappers
remain unchanged unless `native_json=True`. This intentionally
changes those structured payload formats; Platform and invoke codecs are unchanged.

Handler parity is verified on LangGraph 1.0.0 / Pydantic 2.7.4 and LangGraph
1.2.25 / Pydantic 2.14.4. Local installed-wheel Core Tools evidence is separate
from Azure certification; see the [streaming compatibility record](upstream-compatibility.md#streaming-updates-streaming-updates).

#### Stream input and resume migration

Stream uses the existing invoke `command.resume` protocol, not a new resume API.
POST the same command envelope shown above to `/stream`, optionally alongside
`stream_mode`, `subgraphs` and `version`. Resume on the interrupted thread with
the original enabled checkpointer. A Function key is not ownership: configure
the RUN authorizer to enforce it. Authorization and stream-option preflight run
before `context_factory`; the lock covers iteration and cleanup, not merely
response creation. Existing cancellation, caps and error/end framing remain.

This change is marked **breaking** for supported observable contracts:

- Python `StreamRequest.input` is now nullable. Check it before dictionary access;
  command-only requests have no input dictionary.
- Top-level `command` was previously ignored on stream. It is now reserved for
  resume; move ordinary state keys inside `input`. A non-null command beside
  ordinary input returns 422. Legacy null-alternative tolerance matches invoke;
  native JSON mode rejects both keys even if one is null.
- Previously-422 command-only stream requests and opted-in scalar/list/null
  inputs are now admitted. For `native_json=True`, ASGI data frames preserve
  scalar/list/null JSON rather than wrapping a string under `data`. Consume the
  decoded JSON directly. Default legacy wrappers and dictionary frames are unchanged.
- Opted-in native JSON dataclass interrupt prompts are objects, not repr strings.
  Legacy single-mode prompt repr behavior remains unchanged.
  Interrupt IDs and other emitted fields are retained; answer maps keep their IDs
  and JSON values without boolean coercion. Invoke output remains unchanged.

Stream-resume execution failures are sanitized in adapter logs and observer
callbacks even without `context_factory`. This does not redact successful graph
outputs, client-selected debug/task event data, upstream checkpoint error writes,
or application/host logging. Do not put sensitive answers in node exceptions.

Explicit null continues the latest checkpoint only where upstream permits it.
It is not `command.resume: null` (still rejected), historical replay, or an
exactly-once guarantee. Interrupted nodes restart; preceding effects may repeat.
See [verified stream-input evidence](upstream-compatibility.md#stream-input-and-resume-evidence).

### Response

The response is formatted as Server-Sent Events (SSE):

```
Content-Type: text/event-stream
Cache-Control: no-cache
```

```
event: data
data: {"messages": [{"role": "human", "content": "Hello!"}]}

event: data
data: {"messages": [{"role": "human", "content": "Hello!"}, {"role": "assistant", "content": "Hi!"}]}

event: end
data: {}
```

!!! warning "Buffered streaming"
    `LangGraphApp` collects all chunks first, then returns one SSE-formatted response. For true incremental delivery, install `azure-functions-langgraph[streaming]` and use `StreamingLangGraphApp`. Its FastAPI/ASGI transport is an app-wide choice and cannot be mixed with classic routes in the same function app; see [streaming behavior](adapter-reference.md#streaming-behavior).

### Stream error handling

If the graph raises an exception during streaming, an error event is included:

```
event: error
data: {"error": "Graph execution failed: ..."}

event: end
data: {}
```

## Output versions: v1 and v2

Both `invoke` and `stream` accept an optional `version` field (`"v1"` or `"v2"`). It is
forwarded to LangGraph's `graph.invoke(..., version=...)` / `graph.stream(..., version=...)`.
Omit it and the default shape is unchanged; `"v2"` is opt-in per request and requires
`langgraph>=1.1`.

| | Default (v1) | `"version": "v2"` |
|---|---|---|
| `invoke` | `{"output": {"count": 4, "history": [2, 4]}}` | `{"output": {"value": {"count": 4, "history": [2, 4]}, "interrupts": []}}` |
| `stream` event (`stream_mode: "values"`) | `data: {"count": 2, "history": [2]}` | `data: {"type": "values", "ns": [], "data": {"count": 2, "history": [2]}, "interrupts": []}` |

Migration notes:

- Read `output["value"]` instead of `output` for `invoke`, and `event["data"]` instead of the bare
  snapshot for each `stream` event. The state inside is identical.
- `LangGraphApp` `/stream` is still buffered SSE (`StreamingLangGraphApp` is the incremental option); `version` changes the event shape, not the delivery.
- On legacy upstream Pregel methods (e.g. LangGraph 1.0.0), explicit `"v1"` uses the
  existing default output without forwarding an unsupported keyword. Explicit `"v2"` returns
  `422` before execution, even though those methods accept arbitrary keyword arguments.
- On custom graph methods, explicit versions still follow their keyword-forwarding contract;
  methods that cannot accept `version` and unknown values such as `"v9"` return `422`.

The comparison above is asserted offline (no Azure host, network, credentials or model calls)
against real two-node graphs in `tests/test_version_and_async_modes.py`; it skips on `langgraph<1.1`.

### Async nodes with `async_mode=True`

Register a graph whose nodes are `async def` coroutines with `async_mode=True` and the native
`invoke`/`stream` endpoints `await` `graph.ainvoke` / `graph.astream` instead of the synchronous
methods:

```python
langgraph_app.register(graph=async_compiled_graph, name="async_agent", async_mode=True)
```

```bash
curl -X POST http://localhost:7071/api/graphs/async_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"user_text": "Ada", "history": [], "turn_count": 0}}'
```

- The endpoints are async Azure Functions handlers that `await` the graph on the worker's event loop.
- The per-thread lock (graph has a checkpointer and the request carries a `thread_id`) is offloaded
  with `asyncio.to_thread`, so a blocking distributed lock backend never stalls the event loop.
- A `CompiledStateGraph` exposes both sync and async methods, so the flag only selects which one the
  handlers call. A graph exposing only async methods is served async with or without the flag.
- `stream` flushes buffered SSE frames after the run completes; `async_mode` changes how the graph
  is called, not the buffering.

## Health endpoint

### Request

```
GET /api/health
```

### Response

```json
{"status": "ok"}
```

The anonymous liveness probe returns only `{"status": "ok"}` — it never
enumerates registered graphs.

### Detailed inventory

```
GET /api/health/details
```

Returns the registered-graph inventory. This surface is protected by
`health_details_auth_level` (defaults to the app-level `auth_level`), so it
requires a function key unless you opt it into `ANONYMOUS` explicitly.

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

## State endpoint

### Request

```
GET /api/graphs/{name}/threads/{thread_id}/state
```

Returns the current state of a thread for graphs compiled with a checkpointer (graphs satisfying the `StatefulGraph` protocol).
Registrations with `async_mode=True` retrieve state with LangGraph's
`aget_state`, so async-only checkpointers such as `AsyncPostgresSaver` do not
fall back to synchronous checkpoint I/O. Sync registrations continue to use
`get_state`. State values must be JSON-serializable and finite; serialization
failures return HTTP 500 instead of emitting non-standard JSON.

This async routing applies to the native state endpoint above. The experimental
Platform-compatible state and history endpoints still use synchronous graph
state methods; async-only Platform state/history support remains follow-up work.

### Response

```json
{
    "values": {"messages": [...]},
    "next": [],
    "metadata": {"source": "loop", "step": 2},
    "config": {"configurable": {"thread_id": "session-123"}},
    "created_at": "2025-01-01T00:00:00Z",
    "parent_config": null
}
```

| Status Code | Condition |
|-------------|----------|
| 200 | Thread state found |
| 400 | Missing or invalid thread ID |
| 409 | Registered graph does not expose the state method required by its mode |
| 404 | Thread not found or graph is not stateful |
| 500 | Internal error |

## OpenAPI generation

Use [`azure-functions-openapi-python`](https://github.com/yeongseon/azure-functions-openapi-python) with
`azure_functions_langgraph.openapi.register_with_openapi`, which is supported and
supplies route summaries, descriptions and tags. See
[Migrating to azure-functions-openapi-python](#migrating-to-azure-functions-openapi-python) below.

## Migrating to azure-functions-openapi-python

Starting with v0.5.0, OpenAPI spec generation is moving to the dedicated
[`azure-functions-openapi-python`](https://github.com/yeongseon/azure-functions-openapi-python) package.

### Using the bridge

```python
from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.openapi import register_with_openapi

app = LangGraphApp()
app.register(graph=graph, name="agent", request_model=MyRequest)

# Forward route metadata to azure-functions-openapi
count = register_with_openapi(app)
print(f"Registered {count} routes with azure-functions-openapi")
```

The bridge reads route metadata from `LangGraphApp.get_app_metadata()` and forwards it
to `azure_functions_openapi.register_openapi_metadata()`. The Python import package
is `azure_functions_openapi`; the installable distribution is `azure-functions-openapi`
(the project repository retains the `azure-functions-openapi-python` name).
Install the companion through the adapter's extra:

```bash
pip install "azure-functions-langgraph[openapi]"
```

## Error responses

All error responses follow a consistent format:

```json
{
    "error": "error",
    "detail": "Description of what went wrong"
}
```

| Status Code | Condition |
|-------------|-----------|
| 400 | Invalid JSON body |
| 422 | Request validation error (missing/invalid fields) |
| 500 | Graph execution failed, or `Thread lock could not be acquired` / `Thread lock could not be released` when the thread lock backend raises (see [Troubleshooting](troubleshooting.md#native-invoke-or-stream-returns-500-thread-lock-could-not-be-released)) |
| 501 | Stream requested on a graph that does not support `stream()` |
| 404 | Thread not found (state endpoint) |

## Using with checkpointers

Thread-based conversation state is managed through LangGraph's checkpointer
mechanism. Native routes validate the request's `config` before passing it to the
selected graph method. By default, only `config.configurable.thread_id` is
client-selectable. Register additional application keys with
`allowed_configurable_keys`; top-level controls such as `recursion_limit` and
`callbacks` remain server-owned. Unapproved configuration returns HTTP 400. See
[configuration admission](configuration.md#native-client-configuration-admission)
for the allow-list and server-side `graph.with_config(...)` setup.

```python
from langgraph.checkpoint.memory import InMemorySaver

checkpointer = InMemorySaver()
graph = builder.compile(checkpointer=checkpointer)

app = LangGraphApp()
app.register(graph=graph, name="stateful_agent")
```

Then in requests, include `thread_id`:

```json
{
    "input": {"messages": [{"role": "human", "content": "Remember my name is Alice"}]},
    "config": {"configurable": {"thread_id": "session-abc"}}
}
```

Subsequent requests with the same `thread_id` will resume the conversation:

```json
{
    "input": {"messages": [{"role": "human", "content": "What is my name?"}]},
    "config": {"configurable": {"thread_id": "session-abc"}}
}
```

## Invoke-only graphs

If your graph only supports `invoke()` (no `stream()` method), you can still register it. The invoke endpoint works, but the stream endpoint returns a `501` error:

```json
{
    "error": "error",
    "detail": "Graph 'my_agent' does not support streaming"
}
```

## Per-graph authentication

Override the app-level auth for individual graphs:

```python
import azure.functions as func

app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)

# Public graph — no auth required
app.register(graph=public_graph, name="public", auth_level=func.AuthLevel.ANONYMOUS)

# Admin graph — requires master key
app.register(graph=admin_graph, name="admin", auth_level=func.AuthLevel.ADMIN)
```

When `auth_level` is passed to `register()`, it overrides the app-level setting for that graph's native endpoints only. Platform-compatible (`platform_compat=True`) and Durable (`async_runs="durable"`) routes are shared by every graph and use the app-level `auth_level`; a graph *stricter* than the app level is rejected with `ValueError` when those routes are enabled (see [security](security.md#mixed-per-graph-auth-with-platform-or-durable-routes)).

## Local SSE client

The [true-streaming example client](https://github.com/yeongseon/azure-functions-langgraph-python/tree/main/examples/true_streaming_agent#python-local-client-and-offline-checks)
parses complete JSON SSE frames independently of network read boundaries and
includes offline malformed/error/disconnect checks. Classic `LangGraphApp`
responses remain buffered; parsing cannot make them incremental. For incremental
delivery, use the separate experimental `StreamingLangGraphApp` ASGI app with
its documented runtime, dependency and indexing prerequisites. Client disconnect
does not certify server cancellation or rollback.

## Server-owned runtime context

Register an existing graph compiled with `context_schema` without changing its
nodes or tools. For example, if your graph expects `AgentContext` containing a
database dependency and tenant identity:

```python
from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.authorization import AuthorizationContext
from my_graph import graph, AgentContext
from my_security import authorize_thread, verified_principal
from my_dependencies import database


def context_factory(request: AuthorizationContext) -> AgentContext:
    principal = verified_principal(request.request)
    return AgentContext(tenant_id=principal.tenant_id, database=database)


app = LangGraphApp(authorize=authorize_thread)
app.register(graph, "agent", context_factory=context_factory)
func_app = app.function_app
```

`my_security` represents your application's credential verification and ownership
policy, not a built-in authenticator. A Function key is not a user identity;
never trust an unsigned identity header. The factory receives the same RUN
authorization context (graph, validated thread ID or `None`, original request)
after authorization succeeds. It does not authorize the request itself.
Both `/invoke` and `/stream` forward the returned object as `context=...`, without
JSON conversion or exposing it in HTTP metadata. The adapter guarantees that factory
output is not written by the adapter into HTTP bodies, adapter logs, observer
events, or adapter-owned telemetry, and is not persisted into checkpoints by the
adapter. Upstream hands it to checkpointer config at runtime
(`config["configurable"]["__pregel_runtime"].context`). This is upstream execution
behavior, not a persisted checkpoint field added by the adapter. The adapter does
not strip or wrap the upstream runtime.

Three cases fall outside what the adapter can control:
1. Client-selected `tasks` and `debug` stream modes forward upstream task and debug
   payloads, which include exception text raised by graph nodes. A node that puts a
   context value in its own exception message exposes it in those SSE data frames
   before the sanitized terminal error frame.
2. A failed node's exception text is serialized by checkpointers (for example,
   `InMemorySaver` serializing a pending `__error__` channel write).
3. Observers or application code that read the context from shared state (such as
   a `ContextVar`) and raise or log it are application responsibility. Start
   observers execute application code directly.

Guidance: do not put secrets in the factory result or in exception messages of
nodes. Put only non-secret typed dependencies in context. Keep credentials in
clients the context refers to. Application code that copies context into state,
metadata, outputs or logs can disclose or persist it.
See [persistence boundary](configuration.md#runtime-context-and-checkpoints).

Classic sync routes require a synchronous factory. Classic async routes and all
`StreamingLangGraphApp` routes accept a value or awaitable; the latter receive
`StreamingAuthorizationContext`, containing the original ASGI request. ASGI can
await a factory even when executing a synchronous graph in a worker thread.
See [factory lifecycle and errors](configuration.md#context_factory-per-registration).

### Runtime context migration

An explicit **top-level** HTTP `context` key, including `null`, now receives a
sanitized **422** on otherwise admissible native invoke and stream requests,
even without a factory. Its validation detail identifies `loc: ["context"]` and
`type: "extra_forbidden"`, without echoing the value. Existing safety checks
retain precedence: body-byte limits return 413; invalid JSON returns 400; invoke
resume depth/node limits return 400 before model validation (including the
context-key check). Input/config structure and policy checks follow model validation.
Previously it was ignored, never forwarded. Remove that key from existing
clients and configure server-side dependencies with `context_factory` instead.
Other unknown envelope fields retain their existing ignore behavior; a nested
`input.context` remains ordinary graph input, not runtime context. Generated
request schemas describe this targeted exclusion, not a blanket extra-field ban.
The opt-in `native_json=True` envelope follows the same rule. Platform, Durable,
Service Bus, state and health contracts do not use this factory.

Observers handling `RunRejectedReason` exhaustively must also handle
`runtime_context_failed` for unsupported context, factory errors, and sync/async
factory misuse. Only the static reason and ordinary run metadata are supplied,
never the callback result or exception.
Once graph execution starts, upstream errors on context-enabled registrations
(including Pydantic `context_schema` errors before the first node) are reported
to adapter logs and `on_run_failed` as a new static `RuntimeError`, without the
original message, values, traceback or exception chain. HTTP/SSE failure shapes
are unchanged. Cancellation preserves its control-flow meaning; factory and
ASGI graph cancellation suppress the original message and rendered chain.
This protects adapter-emitted logs, observer events and failure bodies. It does
not control third-party exception text, client-selected `tasks` or `debug` stream
data frames containing node exception text, checkpointer error serialization, or
independently emitted application/upstream/host logs. Suppressed exception context
is still inspectable by in-process instrumentation. Successful graph outputs are
not redacted. Runtime context is not persisted by the adapter, but upstream
passes it to checkpointers in runtime config, and a node error message can be
serialized into pending writes by checkpointers.
See the [diagnostic boundary and limits](configuration.md#runtime-context-diagnostic-boundary).

## Existing-app composition (Experimental)

Keep your existing `azure.functions.FunctionApp` and attach a native HTTP
Blueprint. Do not pass `langgraph_app.function_app` to `register_functions`:
Azure's SDK rejects a FunctionApp as a child. Do not export both FunctionApps;
the Python worker requires exactly one top-level application instance.

```python
import azure.functions as func
from azure_functions_langgraph import LangGraphApp
from my_graph import graph  # your existing compiled graph

app = func.FunctionApp()


@app.route(route="existing", methods=["GET"])
def existing_http(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse("existing")


langgraph_app = LangGraphApp()
langgraph_app.register(graph, "agent")
app.register_functions(langgraph_app.to_blueprint())
```

The [runnable example](https://github.com/yeongseon/azure-functions-langgraph-python/tree/main/examples/existing_function_app)
adds the unchanged official basic LangGraph graph next to an existing HTTP and
timer trigger. The timer is ordinary application code, not a new adapter trigger.

### Registration timing and ownership

1. Configure the adapter and register **all** graphs before calling
   `to_blueprint()`. It runs the same topology checks as `.function_app` before
   creating any routes and returns a fresh Blueprint on each call.
2. Call `app.register_functions(blueprint)` **once**, during module import and
   before host indexing. Existing app decorators can run before or after that
   call, provided they also finish before indexing and do not conflict.
3. Late graph registrations, whether before or after `register_functions`, do
   **not** add routes to a previously exported Blueprint or parent app. Azure
   registration copies the current set of builders; it is not a live mount.
   Rebuild the application from scratch after changing graph registrations;
   do not register another full export onto the same app.
4. Handlers retain the adapter and its runtime dependencies. The route set is
   captured, but the adapter is not deep-copied: for example, health details
   reads its live registry. Do not mutate configuration after export. The
   standalone `.function_app` cache and its invalidation behavior are unchanged.

This initial Blueprint API supports **native classic HTTP only**, including
sync/async invocation, buffered SSE, state and health/readiness. Configured
`platform_compat`, `async_runs="durable"` or Service Bus registrations raise
`ValueError` rather than being dropped. This does not expand Platform, Durable,
Service Bus or true-streaming hosting support.

### Non-native composition decision table

The restriction applies to the **adapter being exported**, not to unrelated
triggers already owned by the receiving app. A native-only adapter can be
attached to an existing `FunctionApp` or `azure.durable_functions.DFApp` with
HTTP, timer or Service Bus triggers. A DFApp receiver does **not** enable
Durable export from the adapter.

| Adapter configuration | Standalone `.function_app` | Existing `FunctionApp` | Existing `Blueprint` | Existing `DFApp` |
| --- | --- | --- | --- | --- |
| Native classic HTTP only | FunctionApp | Attach `to_blueprint()` | No direct child registration; see staging below | Attach native `to_blueprint()` |
| `platform_compat=True` | FunctionApp with native + Platform routes | Export rejected | Export rejected | Export rejected |
| `async_runs="durable"` | DFApp with native + lifecycle HTTP routes, orchestrator and activity; requires `durable` extra | Export rejected | Export rejected | Export rejected |
| Any `register_service_bus(...)` | FunctionApp with queue/subscription trigger and native health routes | Export rejected | Export rejected | Export rejected |
| Any combination of the three non-native modes | Standalone construction subject to existing topology/configuration checks | Export rejected | Export rejected | Export rejected |

Service Bus rejection includes queue and topic/subscription bindings, sessions,
session-exclusive registrations and adapters with no HTTP graph registrations.
Native `async_mode=True` invocation is **not** Durable lifecycle mode and remains
within native export support. The standalone column describes the existing app
factory, not certification of every combined topology or deployed lifecycle.

An `azure.functions.Blueprint` is a decorator container, not an application
with `register_functions`. Stage your own triggers on it and register that
Blueprint and the adapter's native Blueprint separately on the one top-level
FunctionApp/DFApp. Do not copy private builders to nest Blueprints. Passing
the adapter's standalone FunctionApp or DFApp as a child is also rejected by
the SDK; it is not a workaround for non-native export restrictions.

**Failure and partial-registration boundary:**

- `parent.register_functions(adapter.to_blueprint())` evaluates the export
  first. A configured non-native surface raises `ValueError` before any child
  reaches the parent. No native subset is exported, and existing parent
  functions/bindings remain unchanged. This rejection does not require a
  Service Bus connection, Durable backend or the Durable SDK extra.
- Successful export is not a transactional mount. Azure SDK registration
  appends builders without checking collisions. Duplicate function names
  fail later at `get_functions()`/worker indexing, and that failure does not
  roll back the appended builders. Rebuild the parent rather than retrying
  registration on the mutated instance.
- Duplicate HTTP method/path bindings with different function names pass SDK
  name validation. Avoid them before registration; host routing is not
  certified by a successful Blueprint export or SDK indexing call.

These boundaries are exercised with real SDK builders in
`tests/test_blueprint_boundaries.py`; native route/auth parity remains covered
by `tests/test_blueprint.py`. They do not claim real-Azure trigger execution,
broker settlement or Durable recovery. The SDK behavior follows its
[registration and name-validation implementation](https://github.com/Azure/azure-functions-python-library/blob/dev/azure/functions/decorators/function_app.py)
and [DFApp inheritance](https://github.com/Azure/azure-functions-durable-python/blob/dev/azure/durable_functions/decorators/durable_app.py).

### Generated names and conflicts

These are the same names and paths as the standalone app. Paths are relative to
the existing host's `extensions.http.routePrefix` (`api` by default).

| Function name | Method | Relative route | Included when |
| --- | --- | --- | --- |
| `aflg_health` | GET | `health` | Always |
| `aflg_health_details` | GET | `health/details` | Always |
| `aflg_health_ready` | GET | `health/ready` | Readiness checks configured |
| `aflg_<name>_invoke` | POST | `graphs/<name>/invoke` | Each graph |
| `aflg_<name>_stream` | POST | `graphs/<name>/stream` | `stream=True` (default) |
| `aflg_<name>_state` | GET | `graphs/<name>/threads/{thread_id}/state` | Graph has supported state capability |

Reserve both function names and overlapping method/path combinations, including
parameterized and catch-all routes. Azure's SDK rejects duplicate function
names at indexing; a Blueprint cannot inspect the receiving app, and this API
does **not** detect or resolve HTTP route collisions. Do not rely on route
registration order. Rename or remove an existing conflicting route before
composition, or use a separate app if its public path cannot change. Health
routes cannot currently be disabled or renamed. Multiple complete adapter
Blueprints in one app collide on health function names even with different
graph names; use one adapter with multiple registered graphs instead.

`LangGraphApp(route_prefix=...)` changes **metadata only**: it must match
`host.json`; it does not add a Blueprint mount prefix or avoid collisions.

### Authorization and topology

Adapter auth is explicit on every generated route, so the existing app's
`http_auth_level` does not override it. Graph invoke/stream/state use a
registration-level override when supplied, otherwise `LangGraphApp.auth_level`
(default `FUNCTION`). Liveness uses `health_auth_level` (default `ANONYMOUS`);
health details and readiness default to the adapter's auth level unless their
respective overrides are set. Existing triggers keep their own auth levels.

Function keys do not identify users or authorize thread ownership; the existing
`authorize` callback still applies. Core Tools does not enforce keys by default,
so local successful HTTP requests are not deployed-auth proof. Lock/checkpointer
topology validation is unchanged and re-evaluated at export; it cannot validate
unrelated application triggers that independently write the same checkpoint
storage. Operators remain responsible for coordinating those writers.
