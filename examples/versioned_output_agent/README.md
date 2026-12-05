# Native Features: Versioned Output and Async Mode

Demonstrates the optional **`version` pass-through** on the native
`invoke`/`stream` endpoints (issue #423). A trivial two-node counter graph
(`increment` → `double`) keeps the focus on the request contract rather than the
graph logic.

`version` is **opt-in per request** and fully backward-compatible — omit it and
you get the current behavior; set it to `"v2"` to receive LangGraph 1.1+'s
unified output shapes.

This example also hosts a second graph, `async_agent`, that shows the native
**async execution surface** (see [Async mode](#async-mode-async_agent) below).

## Prerequisites

- [Azure Functions Core Tools](https://learn.microsoft.com/azure/azure-functions/functions-run-local) v4+
- Python 3.11+
- `langgraph>=1.1` (required for `version="v2"`)

## Run locally

```bash
cd examples/versioned_output_agent
cp local.settings.json.example local.settings.json
pip install -r requirements.txt
func start
```

## Compare v1 and v2 offline

`compare_shapes.py` drives the real `invoke` and `stream` handlers in-process and
prints the default (v1) and `version="v2"` responses side by side. It needs no
Azure Functions host, no network, no credentials and no model calls (the graph
is a deterministic counter):

```bash
cd examples/versioned_output_agent
pip install -r requirements.txt
python compare_shapes.py
```

```
invoke v1: {"output": {"count": 4, "history": [2, 4]}}
invoke v2: {"output": {"value": {"count": 4, "history": [2, 4]}, "interrupts": []}}
stream v1: [{"count": 1, "history": []}, {"count": 2, "history": [2]}, {"count": 4, "history": [2, 4]}]
stream v2: [{"type": "values", "ns": [], "data": {"count": 1, "history": []}, "interrupts": []}, ...]
```

(The `stream v2` line is truncated here; it has one `StreamPart` per snapshot.)
From a repository checkout without the package installed, prefix with
`PYTHONPATH=../../src`. The same comparison is asserted by
`tests/test_versioned_output_example.py`, which skips cleanly on `langgraph<1.1`.

**Client migration:** with `version="v2"` read `output["value"]` instead of
`output` for `invoke`, and read `event["data"]` (plus `event["type"]`) instead
of the bare snapshot for each `stream` event. The state inside is unchanged.
Omitting `version` keeps the default shape; nothing changes unless you opt in.

## Test

### Default (no `version`) — legacy output

`invoke` returns the graph's final **state dict** under `output`:

```bash
curl -X POST http://localhost:7071/api/graphs/versioned_output_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"count": 1, "history": []}}'
```

```json
{"output": {"count": 4, "history": [2, 4]}}
```

### `version: "v2"` — unified `GraphOutput` shape

With `"version": "v2"`, `invoke` returns LangGraph's `GraphOutput`, serialized as
`{"value": <state>, "interrupts": [...]}`:

```bash
curl -X POST http://localhost:7071/api/graphs/versioned_output_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"count": 1, "history": []}, "version": "v2"}'
```

```json
{"output": {"value": {"count": 4, "history": [2, 4]}, "interrupts": []}}
```

### Streaming with `version: "v2"` — unified `StreamPart` events

Without `version`, `stream` emits `stream_mode`-shaped events. With `"version":
"v2"`, each SSE `data` event is a unified `StreamPart`
`{"type", "ns", "data", "interrupts"}`:

```bash
curl -X POST http://localhost:7071/api/graphs/versioned_output_agent/stream \
  -H "Content-Type: application/json" \
  -d '{"input": {"count": 1, "history": []}, "stream_mode": "values", "version": "v2"}'
```

```
event: data
data: {"type": "values", "ns": [], "data": {"count": 1, "history": []}, "interrupts": []}

event: data
data: {"type": "values", "ns": [], "data": {"count": 2, "history": [2]}, "interrupts": []}

event: data
data: {"type": "values", "ns": [], "data": {"count": 4, "history": [2, 4]}, "interrupts": []}

event: end
data: {}
```

> **Streaming is buffered SSE.** As with every `/stream` endpoint in this
> package, chunks are collected during execution and flushed after the run
> completes — `version="v2"` changes the **event shape**, not the buffering
> behavior.

### Unsupported `version`

Passing a `version` to a graph whose `invoke`/`stream` does not accept one (e.g.
`langgraph<1.1` or a custom structural graph) returns a clear `422` rather than
an opaque server error:

```json
{"error": "error", "detail": "Graph 'versioned_output_agent' does not accept a 'version' argument (requires langgraph>=1.1)"}
```

## Async mode (`async_agent`)

`async_graph.py` defines a second deterministic graph whose nodes are `async def`
coroutines. `function_app.py` registers it with `async_mode=True`, so the native
`invoke`/`stream` endpoints `await` `graph.ainvoke` / `graph.astream` instead of
the synchronous methods. `await asyncio.sleep(0)` in each node stands in for real
awaitable I/O (an async HTTP client, an async DB driver, etc.). No LLM is called.

- **`async_mode=True`** routes the endpoints through async Azure Functions
  handlers that `await` the graph on the worker's event loop.
- The per-thread lock (used when the graph has a checkpointer and the request
  carries a `thread_id`) is offloaded with `asyncio.to_thread`, so a blocking
  distributed lock backend never stalls the event loop.
- A `CompiledStateGraph` exposes **both** sync and async methods, so the same
  graph still works on the default (sync) path; the flag just selects which
  method the handlers call. A graph exposing **only** async methods is served
  async automatically, with or without the flag.

```bash
curl -X POST http://localhost:7071/api/graphs/async_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"user_text": "Ada", "history": [], "turn_count": 0}}'
```

```json
{"output": {"user_text": "Ada", "history": ["Hello, Ada!"], "turn_count": 1, "last_reply": "Hello, Ada!"}}
```

`stream` consumes `graph.astream` with `async for` and flushes buffered SSE
frames after the run completes (`async_mode` changes how the graph is called,
not the buffering):

```bash
curl -X POST http://localhost:7071/api/graphs/async_agent/stream \
  -H "Content-Type: application/json" \
  -d '{"input": {"user_text": "Ada", "history": [], "turn_count": 0}, "stream_mode": "values"}'
```

The same behavior is asserted offline by `tests/test_versioned_output_example.py`.

### Health check

```bash
curl http://localhost:7071/api/health
```
