# Service Bus Agent — Queue-Driven LangGraph

This example drives a LangGraph graph from an **Azure Service Bus queue**
message via `LangGraphApp.register_service_bus`, instead of (or in addition to)
the HTTP endpoints. Each delivered message is mapped to a single graph
`invoke` call.

## When to use this example

Use a Service Bus trigger when work arrives as **messages** rather than
synchronous HTTP requests — background jobs, fan-out/fan-in pipelines, or
decoupling a producer from graph execution with a durable buffer and
at-least-once delivery. For request/response interactions where the caller
waits for the result, use the HTTP `register(...)` surface instead.

### HTTP vs Service Bus

| | HTTP (`register`) | Service Bus (`register_service_bus`) |
|---|---|---|
| Invocation | Synchronous `POST /api/graphs/{name}/invoke` | One graph run per queue/topic message |
| Caller gets result | Yes — in the HTTP response | No — use `result_handler` to route output |
| Delivery | At-most-once (request fails, caller retries) | At-least-once (binding abandons/retries) |
| Backpressure | Caller-driven | Queue buffers + Functions scale-out |
| Best for | Interactive request/response | Background jobs, decoupled pipelines |
| Errors | Returned to caller | **Not swallowed** → message abandoned/retried |

A single graph may be registered on **both** surfaces.

## Files

- `graph.py` — the compiled graph (single `handle` node)
- `function_app.py` — `register_service_bus` wiring for a queue trigger (`SERVICE_BUS_SESSIONS=true` for a session-enabled queue)
- `session_demo.py` — offline session-to-thread routing demo (own checkpointed counter graph)
- `host.json`, `local.settings.json.example`, `requirements.txt`

## App Settings

| Setting | Description | Default |
|---|---|---|
| `ServiceBusConnection` | App-setting name holding the Service Bus connection string / FQNS | — |
| `SERVICE_BUS_QUEUE_NAME` | Queue to bind the trigger to | `langgraph-jobs` |
| `SERVICE_BUS_SESSIONS` | `true` binds a session-enabled queue (`session=True`) | off |

## Local development

```bash
cp local.settings.json.example local.settings.json
# Fill in ServiceBusConnection with your namespace connection string

pip install -r requirements.txt
func start
```

Send a message to the `langgraph-jobs` queue (via the Azure portal, Service
Bus Explorer, or `az servicebus`). The function maps the message body to the
graph input and runs `invoke` once per message.

## Message mapping

By default (`default_message_mapper`), the message body is decoded as UTF-8 and
parsed as JSON:

- A JSON **object** is passed through as the graph input verbatim.
- Any other value (or non-JSON text) is wrapped as
  `{"messages": [{"role": "human", "content": <text>}]}`.

Pass `input_mapper=...` to `register_service_bus` to customize this.

## Thread state and locking

By default runs are **threadless** — no `thread_id` is derived and no lock is
taken. Pass `thread_id_factory=...` to derive a checkpoint `thread_id` from a
message; when it returns a value **and** the graph has a checkpointer, the
app-level `thread_lock` guards the run so concurrent deliveries for the same
logical thread do not mutate checkpoints concurrently. Acquisition waits up to
`lock_timeout=5.0` seconds per delivery before `ThreadContentionError` fails the
invocation for broker retry. Set a finite non-negative `lock_timeout` on
`register_service_bus` to tune the ceiling (`0.0` restores immediate failure).
The async handler offloads waiting and releases tokens acquired after cancellation.

Budget waiting **plus execution and settlement** below the message/session lock,
host auto-renewal and function timeout limits, with shutdown/cleanup margin.
The adapter does not renew broker locks or enable sessions by default. A lock
backend must honor its timeout; distributed SDK calls also need bounded network
timeouts. Retries can still exhaust `maxDeliveryCount` and dead-letter a valid
message. Delivery is at-least-once, never exactly-once: make graph side effects
and result handlers idempotent. See the
[full contention and cancellation guidance](../../README.md#service-bus-trigger-experimental).

## Error handling

Graph exceptions are **not swallowed** — a failing run propagates so the
Service Bus binding abandons the message and it is retried / dead-lettered
according to your queue's delivery policy. This package ships **no** Service
Bus output binding; to publish a result, pass a `result_handler(result, msg)`.

## Telemetry

Message bodies and application-property values are **never** included in
telemetry. Runs carry a `trigger_type="service_bus"` correlation field on the
`RunContext` so Service Bus-driven runs are distinguishable from HTTP runs in
your observer.

## Session-enabled queue (option)

Set `SERVICE_BUS_SESSIONS=true` (and point `SERVICE_BUS_QUEUE_NAME` at a
**session-enabled** queue) to register the same graph with
`register_service_bus(..., session=True)`. The message **session id** then maps to
the graph checkpoint **`thread_id`**, and the adapter refuses unsupported
topologies. The real session path needs a session-enabled queue in Azure and is
not exercised by the offline demo or tests (they only check the trigger binding
sets `is_sessions_enabled`).

> The demo below is an offline illustration using a **synthetic message object**
> (`session_demo.py`). No Service Bus namespace, credentials, network or extra
> runtime dependency is needed, and it does **not** verify behaviour against a
> real Service Bus namespace.

### Run the offline demo

From the repository root (works against a source checkout, no `func`/Azure needed):

```bash
cd examples/service_bus_agent
PYTHONPATH=../../src python session_demo.py
```

Expected output (abridged):

```text
same_session: {'seen': ['a', 'b'], 'turns': 2}
other_session: {'seen': ['c'], 'turns': 1}
redelivered: {'seen': ['a', 'b', 'b'], 'turns': 3}
missing_session: session mode requires a nonempty message session_id
missing_session_ran_graph: False
factory_mismatch: thread_id_factory must match message session_id in session mode
contention: Thread 'order-1' for graph 'agent' is currently in use; message will be retried by the broker
...
```

The scenarios are asserted by `tests/test_service_bus_agent_example.py`:

```bash
PYTHONPATH=src python -m pytest tests/test_service_bus_agent_example.py -q
```

### What it demonstrates

| Scenario | Behaviour |
|---|---|
| Two messages, same `session_id` | Same checkpoint `thread_id` → state accumulates (`turns == 2`) |
| Different `session_id` | Separate thread → independent state (`turns == 1`) |
| Missing / blank `session_id` | `ValueError` **before** the graph runs |
| `thread_id_factory` disagrees with `session_id` | `ValueError`; a factory may only repeat the session id |
| Redelivery of the same `message_id` | Graph runs **again** (`turns == 3`) — no dedup |
| Same thread already locked | `ThreadContentionError` so the broker retries |
| `session_exclusive=True` on an isolated app | Application thread lock is skipped |
| `session_exclusive=True` with HTTP graphs, a second entity, Platform/Durable routes, no `session=True`, or `cardinality != "one"` | Rejected at registration with `ValueError` |

### Who guarantees what

Keep these three mechanisms separate:

1. **Broker session ordering** — Service Bus delivers messages of one session
   to one receiver at a time, in order, while that receiver holds the session
   lock. This is a broker guarantee; the package neither provides nor renews it.
2. **Package thread lock** (`ThreadLock`) — an application-level lock keyed by
   `(graph, thread_id)` that guards checkpoint writes. In `session=True` mode it
   is **still taken by default** (it is not replaced by the session lock), with
   the bounded `lock_timeout` wait described in
   [Thread state and locking](#thread-state-and-locking).
   It is only skipped with `session_exclusive=True`, an explicit operator
   assertion that this entity is the single checkpoint writer and session
   ownership lasts through execution. That assertion is not verified against
   Azure here.
3. **At-least-once delivery** — neither of the above makes processing
   exactly-once. A failed or lock-expired delivery is redelivered and the graph
   runs again; make graph side effects and result handlers idempotent.

The demo's `MemorySaver` checkpointer is in-process only; use a durable
checkpointer for real deployments.
