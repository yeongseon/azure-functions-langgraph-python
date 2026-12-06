# PRD: Azure Functions LangGraph

## Problem

LangGraph is a framework for building stateful AI agents with LLMs. Developers using Azure Functions have no straightforward way to deploy LangGraph agents as serverless HTTP endpoints. The options are:

1. **LangGraph Platform**: LangChain's hosted solution, which is paid and not Azure-native.
2. **Manual wiring**: Write boilerplate to bridge LangGraph's `invoke()` or `stream()` to Azure Functions HTTP handlers.
3. **Container deployment**: Deploy LangGraph Server in a container, losing serverless benefits.

## Solution

`azure-functions-langgraph` provides a thin integration layer that hosts existing LangGraph graphs and Functional API entrypoints as Azure Functions HTTP endpoints with minimal registration wiring. LangChain and Deep Agents graphs are explicit adoption targets; their verified scope is recorded in the compatibility matrix.

## Target Users

- Developers already using LangGraph, LangChain agents, or Deep Agents who want to deploy existing graphs on Azure Functions.
- Teams building AI agents on Azure who prefer LangGraph's graph abstraction.
- Organizations that need serverless deployment without vendor lock-in to LangGraph Platform.

## Current adoption requirements

The highest-priority product requirement is equivalent upstream graph behavior,
with no changes to graph nodes, tools, middleware, reducers or storage logic to
work around the adapter. Preserve input/output, runtime context, supported stream
modes, namespaces, interrupt/resume and supplied checkpoint semantics across
applicable execution paths. The [design](DESIGN.md#upstream-api-compatibility-design)
defines the target contracts and security boundaries; the
[compatibility matrix](docs/upstream-compatibility.md) distinguishes verified
behavior from gaps and planned work. Support for arbitrary Python objects or
all LangGraph Platform/SDK APIs over HTTP is not a product requirement.

## Current scope hold: true HTTP streaming

As decided on 2026-12-06 in the [adoption-first roadmap (#410)](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410), prioritize upstream graph/Functional API compatibility, minimum/current dependency verification, the native install-to-invoke/deploy path, and simplification. Classic `LangGraphApp` stream routes remain buffered SSE; preserving supported upstream stream modes and resume behavior is still core adapter work.

The shipped opt-in `StreamingLangGraphApp` provides true HTTP streaming and remains **Experimental**. Defer feature expansion and graduation of that transport: no new endpoints/classes, transport abstractions, hosted v3 event streaming, broader Platform/SDK parity, or new examples/certification matrices for the expansion. Do not make true streaming the default or a release-readiness requirement. Preserve existing public behavior, evidenced correctness/security fixes, existing regression coverage, required release gates, and agreed contributor work; this is not a removal or deprecation decision.

Revisit only after the core adoption/compatibility and deployment baseline is stable, concrete user demand or an adapter-owned gap is demonstrated, and the maintainer explicitly approves a bounded proposal with incremental-delivery, cancellation and hosting evidence. No release or date is committed. The roadmap issue governs sequencing.

## Core Capabilities

### Core adapter

1. **Graph Registration**: Accept compiled graphs from LangGraph and auto-register HTTP endpoints.
2. **Invoke Endpoint**: `POST /api/graphs/{name}/invoke` for synchronous graph execution.
3. **Stream Endpoint**: `POST /api/graphs/{name}/stream` for SSE streaming responses.
4. **Health Endpoint**: Anonymous `GET /api/health` liveness probe (`{"status": "ok"}`) plus protected `GET /api/health/details` for the registered-graph inventory.
5. **Thread Support**: Pass `thread_id` via config for checkpointer-backed conversation state.
6. **Error Handling**: Consistent JSON error responses (400, 422, 500).
7. **State Endpoint**: `GET /api/graphs/{name}/threads/{thread_id}/state` for thread state inspection.
8. **Auth Level Configuration**: Per-graph auth level overrides.

### Optional extensions

1. **Azure-native persistent storage**: Azure Blob Storage checkpointer and Azure Table Storage thread store for conversation persistence.
2. **LangGraph Platform API Compatibility** *(experimental, opt-in)*: Mirror the LangGraph Platform REST API so `langgraph_sdk` can connect. Framed as an **optional** surface layered on the Core adapter; see "Product boundary" below.
3. **Durable Functions Integration**: Use Durable Functions for long-running agent executions without holding an HTTP request open (create/poll/cancel). This lifts the HTTP request-response limit (about 230 s), **not** the Function execution timeout: activity functions are subject to the same `functionTimeout` as other Azure Functions (Consumption: default 5 min, maximum 10 min; other plans per `host.json`), so a single graph-running activity must still fit that limit. Multi-step workloads should be split across activities.
4. **OpenAPI Generation**: Integration with `azure-functions-openapi-python` for auto-generated API docs.

## Product boundary: Core adapter vs Experimental Platform Compatibility

This package is, first and foremost, **the most natural way to deploy an
already-built LangGraph graph on Azure Functions**, acting as a *deployment adapter*. It
is deliberately **not** a reimplementation of LangGraph Platform on Azure
Functions. To keep that identity crisp, the surface is split into two layers:

- **Core adapter (stable).** Graph registration, `invoke` / `stream` / `state`
  endpoints, health probes, auth, route and endpoint metadata, and checkpointer
  pass-through. This is the supported product and the reason the package exists.
- **Experimental Platform Compatibility (optional, opt-in).** The
  `langgraph_sdk`-compatible thread / run / assistant / state surface under
  `src/azure_functions_langgraph/platform/`. It is a convenience for teams that already speak the Platform API, but it is layered
  *on top of* the Core adapter and is not the package's core promise.

**`platform_compat=False` is the default, and that default is the intentional
expression of this boundary**. The Core adapter is always on; the Platform
surface is something you explicitly opt into with `platform_compat=True`.

### Store terminology (three distinct concepts)

These are frequently conflated; they are **not** the same thing:

- **Checkpointer** (e.g. `AzureBlobCheckpointSaver`): persists *graph execution
  state* (LangGraph checkpoints) so a thread can resume. This is LangGraph's
  `BaseCheckpointSaver` contract.
- **`AzureTableThreadStore`**: a *Platform thread-metadata registry* (thread
  records, status, run locks) backing the experimental Platform Compatibility
  routes. It exists to serve the Platform surface, not graph execution.
- **LangGraph `BaseStore`**: LangGraph's *long-term, cross-thread memory*
  abstraction. **This package does not implement `BaseStore`**; do not confuse
  `AzureTableThreadStore` (Platform thread registry) with it.

## Non-Goals

- Replacing LangGraph: we are a deployment adapter, not a framework.
- Building our own graph runtime: we delegate entirely to LangGraph's `invoke()`/`stream()`.
- Supporting LangGraph.js: Python only.

## Success Metrics

- Zero-boilerplate deployment: user registers a graph and gets HTTP endpoints.
- Representative existing Graph API, Functional API, LangChain and Deep Agents graphs run without changing business logic; report exact verification and limitations.
- Compatible with LangGraph checkpointers for stateful conversations; compare state, output, tool calls and applicable events with native upstream execution.
