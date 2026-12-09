# FAQ

## Can I register an uncompiled StateGraph directly?

No. You must call `.compile()` on your `StateGraph` before passing it to `register()`. This is by design — the library is a deployment adapter, not a graph builder. Compiling the graph ensures checkpointers are configured and the graph is validated before registration.

```python
# Correct
graph = builder.compile()
app.register(graph=graph, name="agent")

# Wrong — will raise TypeError
app.register(graph=builder, name="agent")
```

## Does this support true SSE streaming?

`LangGraphApp` returns buffered SSE: it collects all chunks from `graph.stream()` and returns them after the run completes. This is the classic adapter's implementation choice, not an Azure Functions worker limitation.

For true incremental SSE, install the `streaming` extra and use the experimental `StreamingLangGraphApp`. It uses the app-wide FastAPI/ASGI transport on Azure Functions runtime 4.34.1+, so it cannot share one function app with classic `LangGraphApp` routes. See [streaming behavior](adapter-reference.md#streaming-behavior).

## How does thread_id work?

Thread IDs enable conversation state through LangGraph's checkpointer mechanism. Pass `thread_id` in the request body under `config.configurable`:

```json
{
    "input": {"messages": [{"role": "human", "content": "Hello"}]},
    "config": {"configurable": {"thread_id": "session-123"}}
}
```

Native routes pass validated `config` to the selected graph method. By default,
only `config.configurable.thread_id` is client-selectable; additional application
keys need `allowed_configurable_keys` at registration. Unapproved keys and
top-level controls such as `recursion_limit` return HTTP 400. See
[configuration admission](configuration.md#native-client-configuration-admission).
The checkpointer, configured when compiling the graph, handles state persistence.

## Is LangGraph required at import time?

The `LangGraphApp` class uses a lazy import. You can `import azure_functions_langgraph` without `langgraph` installed — the `ImportError` only occurs when you access `LangGraphApp` without the required dependencies.

However, `langgraph` is listed as a dependency and will be installed automatically with `pip install azure-functions-langgraph`.

## Can I use this with any graph, not just LangGraph?

Yes. The library uses `typing.Protocol` for graph acceptance. Any object with an `invoke(input, config)` method satisfies `InvocableGraph` and can be registered. If it also has a `stream(input, config, stream_mode)` method, it satisfies `LangGraphLike` and the stream endpoint works too.

Native routes also accept an async-only graph with `ainvoke()` and use
`astream()` for streaming when available. Platform-compatible routes require
synchronous methods and reject async-only graphs. See
[graph registration](configuration.md#graph-registration).

## Can I register multiple graphs?

Yes. Each graph gets its own set of endpoints:

```python
app = LangGraphApp()
app.register(graph=support_graph, name="support")
app.register(graph=sales_graph, name="sales")
```

This creates:

- `POST /api/graphs/support/invoke`
- `POST /api/graphs/support/stream`
- `POST /api/graphs/sales/invoke`
- `POST /api/graphs/sales/stream`
- `GET /api/health` (liveness probe; `GET /api/health/details` lists all, protected by default)

## What authentication options are available?

`LangGraphApp` supports Azure Functions authentication levels:

- `AuthLevel.ANONYMOUS` — no authentication (emits `UserWarning` when opted-in at app level)
- `AuthLevel.FUNCTION` (default) — requires function key
- `AuthLevel.ADMIN` — requires master key

```python
import azure.functions as func

app = LangGraphApp()  # FUNCTION is the default
```

## How is this different from LangGraph Platform?

| Feature | LangGraph Platform | azure-functions-langgraph |
|---------|-------------------|--------------------------|
| Hosting | LangChain Cloud (paid) | Your Azure subscription |
| Streaming | True SSE | Buffered SSE on `LangGraphApp`; optional native incremental SSE on Experimental `StreamingLangGraphApp` |
| Threads | Built-in | Via LangGraph checkpointer |
| Infrastructure | Managed | Azure Functions (serverless) |
| Cost model | Per-seat/usage | Azure Functions pricing |

## Does this work with Azure Functions v1?

No. This package requires the Azure Functions Python **v2 programming model** (the decorator-based model using `azure.functions.FunctionApp`).

## What Python versions are supported?

Python 3.11, 3.12, 3.13, and 3.14.

## What is the state endpoint?

The state endpoint (`GET /api/graphs/{name}/threads/{thread_id}/state`) lets you inspect the current state of a conversation thread. It's only available for graphs compiled with a checkpointer (graphs satisfying the `StatefulGraph` protocol).

## Can I set different auth levels per graph?

Yes, as of v0.2.0. Use the `auth_level` parameter in `register()`:

```python
app.register(graph=public_graph, name="public", auth_level=func.AuthLevel.ANONYMOUS)
app.register(graph=private_graph, name="private", auth_level=func.AuthLevel.FUNCTION)
```

This overrides the app-level `auth_level` for that specific graph's native endpoints. Platform-compatible (`platform_compat=True`) and Durable (`async_runs="durable"`) routes are shared by every graph and use the app-level `auth_level`; a graph *stricter* than the app level is rejected with `ValueError` when those routes are enabled (see [security](security.md#mixed-per-graph-auth-with-platform-or-durable-routes)).

## How do I generate OpenAPI specs?

Use the dedicated [`azure-functions-openapi-python`](https://github.com/yeongseon/azure-functions-openapi-python) package.

Starting with v0.5.0, `LangGraphApp` exposes a metadata API (`get_app_metadata()`) and a bridge module (`azure_functions_langgraph.openapi.register_with_openapi`) that forwards route metadata to `azure-functions-openapi-python` for spec generation. See the [Usage Guide](usage.md#migrating-to-azure-functions-openapi-python) for migration details.
