# Upstream LangGraph Compatibility Matrix

This document records the verification status of official LangGraph scenarios
hosted through `azure-functions-langgraph` HTTP endpoints.

Non-selected upstream examples are not certified. The LangGraph roster is limited
to the seven representative official Python scenarios selected in
[`examples/official_langgraph_cases.json`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/official_langgraph_cases.json).
The manifest and adoption matrix separately record optional LangChain and Deep Agents probes;
it does not expand the seven-case LangGraph aggregate or CI parity gate roster.
No universal upstream coverage, exhaustive census, provider matrix, or cloud
certification is claimed.

Status values reflect verified execution in this repository or recorded historical
deployments, such as the Basic Azure run on published 0.14.2. Work in progress in
open pull requests is labeled as not yet merged when applicable.

## Current published-wheel status

Published `0.17.0` carries native `command.resume` and `native_json`. The published
and candidate **CI parity gate rosters** now contain the same six scenarios:
basic StateGraph, calculator tools with a deterministic fake model, streaming
updates, parallel Send, Functional API tasks, and interrupt/resume. Postgres
conversation memory and the optional adoption probes are not in this roster.

Published-wheel handler runs of all six scenarios passed on the minimum and
current dependency lanes on 2026-12-07, as recorded in
[the published-roster update](https://github.com/yeongseon/azure-functions-langgraph-python/pull/1232)
and [its verification record](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1114#issuecomment-7482484414).
These are installed-handler results. They do not establish a local Functions host
run of published `0.17.0` for Functional API or interrupt/resume, or Azure evidence
for that installed published wheel. Historical `0.14.2` Azure and local-host runs
retain their original artifact and scope.

### Earlier candidate validation

Merged pull request #1136 initially established the installed-wheel CI parity
gate roster for basic StateGraph, calculator tools and streaming updates.
Subsequent candidate comparisons added parallel Send, Functional API tasks and
interrupt/resume before their published-roster promotion above. Candidate streaming
requires separate nested fake-model implicit/v1 traces on minimum and implicit,
version 1 and version 2 traces on current. The official minimum v2 result remains
blocked; CI roster runs are installed-handler evidence, not local-host or Azure evidence.

Candidate `0.16.0` built from main `ec1f614` was first checked under Core Tools on
2026-12-04, when interrupt/resume was blocked on minimum because the v3 event driver
was coupled to the invoke comparison. The interrupt case now reports four
independent contracts ([split](testing.md#interrupt-contract-split-1160)): basic
invoke and `Command(resume=...)` versus hosted `command.resume`, output version 1 and 2
streams, upstream v3 events (separate `official_langgraph_interrupt_v3` selection,
blocked where `stream_events` is absent) and hosted HTTP v3 (**unsupported**, not
verified). The invoke contract passes on the exact declared floor, the
resolver-selected minimum and current lanes. See the
[historical stream artifact record](testing-functional-task.md#stream-artifact-follow-up)
and [#1160](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1160).

## Native HTTP API boundary

This source-level inventory starts at `a38defa`; the runtime-context row includes
the change described below. It is not blanket execution evidence.
Graph-internal LangGraph behavior is distinct from features exposed by HTTP.
Planned work is described in the [design](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md#upstream-api-compatibility-design).

| Contract | Current Native HTTP scope |
| --- | --- |
| Invoke and async invoke | Dictionary input by default; opt-in JSON scalar/list/null via `native_json=True`; explicit resume command; output version 1 or 2 on capable upstream versions. |
| Classic / true stream | Invoke-equivalent input: dictionary or explicit command.resume; opt-in native_json accepts any finite JSON including null. String/list modes, optional subgraphs and version negotiation compose with resume. Classic buffers SSE; ASGI delivers incrementally. See verified stream-input evidence below. |
| Multiple stream modes / subgraph event option | Handler parity on LangGraph 1.0.0 (implicit v1) and 1.2.25 (implicit/explicit v1 and v2): updates+custom and nested deterministic fake-model messages preserve namespaces and ordering. Local installed-wheel Core Tools also verified on 1.2.25; not Azure/provider certification. |
| Runtime context | Optional per-registration server-owned `context_factory` forwards the typed object on native invoke/stream; explicit selected-method capability required. HTTP top-level `context` is rejected. See [wiring and migration](usage.md#server-owned-runtime-context). Platform retains its separate contract. |
| State and persistence | Existing native state read where exposed; supplied graph/checkpointer/store remain in-process upstream components. No native state-history/update or general replay HTTP contract. |
| Event streaming v3 | No native HTTP event-stream v3 contract; not equivalent to v2 stream. |
| LangChain create_agent / Deep Agents | Bounded substituted-model no-context installed-wheel handler and local-host probes below, plus a separate [create_agent context/middleware/structured-output probe](#langchain-adoption-langchain-create-agent). Deep Agents current optional lane only; minimum unresolved/unimportable. No broader ecosystem certification. |

See the linked design and roadmap for implementation owners. Do not interpret
the selected LangGraph example results below as complete LangChain or Deep
Agents certification.

Runtime context has registered-route regressions with a real `context_schema`
graph, including classic sync/async and ASGI invoke/stream, plus an installed-wheel
registered-handler diagnostic attached to the existing basic scenario. Candidate
`0.16.0` was compared directly versus hosted handlers on LangGraph `1.0.0` and
`1.2.25`; both passed. This supplemental diagnostic does not modify the official
graph, add a catalog entry, or certify Core Tools/Azure context execution.
Reproduce after `make build` with
`make certify-examples-candidate WHEEL=/path/to/candidate.whl CERTIFY_ARGS='--parity --examples official_langgraph_basic --dependencies minimum'`
and repeat with `--dependencies current`. Results are under
`diagnostics.runtime_context` in the runner's `parity.json`.

### Stream input and resume evidence

The #1114/#1115 follow-up reran installed handlers and buffered Core Tools on
candidate `0.16.0` from runtime source `c84fd9c`, archive SHA-256
`9892920bce2291c0205e232a7f7f83fbbf4c5ea45e27bcb12cc706b191f07104`.
Initial runs were December 4 UTC; reviewed reruns were December 5 UTC.
Current LangGraph `1.2.25` executes output versions 1 and 2; minimum `1.0.0` executes legacy v1
and rejects unsupported v2. Interrupt stream evidence additionally compares
pending/final saved values and next nodes, cleared IDs, rejection checkpoint
field preservation and zero decisions. This compares pending values/next/interrupt
ID after refusals, not checkpoint IDs or intermediate writes. See [interrupt scope and exact lanes](testing.md#official-interrupt-and-resume-local-findings)
and [Functional artifact evidence](testing-functional-task.md#stream-artifact-follow-up).
Those December 4-5 runs used a candidate wheel, with no published-wheel or Azure
execution. The later [published 0.17.0 handler results](#current-published-wheel-status)
are separate evidence. Hosted-returned thread identity, historical replay and
cross-execution ID equality remain unclaimed.

The existing Functional API and approval scenarios now include separate
`diagnostics.streams` comparisons without changing their original driver evidence
or the shared CI roster/policy. Direct upstream iterators are compared with parsed
hosted SSE data plus terminal frames, not described as native SSE.

Verified on Python **3.11.15**:

- Minimum **LangGraph 1.0.0**, **langchain-core 0.3.67**, **Pydantic 2.7.4**,
  **azure-functions 1.21.0**, no optional extras: classic sync/async handlers,
  explicit v1 and pre-execution rejection of unsupported v2.
- Current **LangGraph 1.2.25**, **Pydantic 2.14.4**: classic and true-streaming
  sync/async handlers, output versions 1 and 2, scalar Functional API input and completed same-thread
  null continuation; structured approval prompts and ID-map resume to approval
  and rejection on the same checkpoint thread. Malformed commands, denied
  ownership, context-factory ordering and multi-mode/subgraph composition have
  registered-route regressions. Corrupting values, prompt, ID, decision or terminal
  frames fails the comparison.
- Installed candidate wheel **0.16.0**, built from this change on base `f72c5de`:
  local buffered Core Tools **4.8.0** / Azurite **3.35.0** passed both scenarios
  on **LangGraph 1.2.25**, **langchain-core 1.9.1**, **Pydantic 2.14.4**,
  **azure-functions 1.26.0**. The harness stopped its owned process groups and
  removed temporary keys/logs/storage. This run does not establish true-streaming
  Core Tools input/resume delivery or cloud behavior.

Reproduce after `make build`:

```bash
make certify-examples-candidate WHEEL=/path/to/candidate.whl \
  CERTIFY_ARGS='--parity --examples official_langgraph_functional official_langgraph_interrupt --dependencies current --local-host --host-port 17581 --storage-port 18610 --output-dir /path/to/evidence'
```

Choose free ports. Request the separate `official_langgraph_interrupt_v3`
selection to probe upstream v3 events; it is blocked on LangGraph without the driver
and never replaced by invoke or v1 stream results. Interrupt IDs are checked against
each run's checkpoint, not equated across independent executions. No historical
replay, exactly-once effects, restart persistence or Azure certification is claimed
by these candidate runs. See [wire migration](usage.md#stream-input-and-resume-migration).

## Representative Scenario Matrix

CI artifact lanes have separate stream contracts. Published-wheel onboarding
requires explicit updates/v1, success/error/end frames and v3 rejection on both
registered handlers on minimum and current dependencies; no blocked streaming
report is accepted. Candidate certification retains updates/v2, supplemental
multi-mode/message/subgraph checks, and exact minimum v2 blocker accounting with
hosted rejection evidence. Both lanes still require the deterministic Send
output, reducer, state and causal-order comparison. A published streaming-updates v1 pass is not
v2 or resume evidence; the Functional API and interrupt cases carry their own
per-version contracts. The 0.17.0 handler results in the table refer to the
[published-wheel record above](#current-published-wheel-status); dated local-host
and Azure evidence remains separate. See the [lane policy](testing-streaming-parity.md#what-is-compared).

| Scenario / API | Pinned upstream source | Original model / backend | Original scenario status | Execution evidence | Hosted differences / substitutions | Blocker / limit |
| --- | --- | --- | --- | --- | --- | --- |
| `basic-stategraph` | [Define and update state guide](https://github.com/langchain-ai/docs/blob/42bc913ad89c7f288667184ae9fc485d9fa28023/src/snippets/code-samples/langgraph-graph-api-state-define-py.mdx) (`42bc913`) | None (deterministic `AIMessage`) / stateless | Azure verified | Published `0.17.0`: installed handlers on minimum/current (2026-12-07). Historical published `0.14.2` on Flex Consumption (`koreacentral`, 2026-11-26, exact deployed packages uncaptured); local wheel `0.14.2` and unit tests | HTTP JSON dict input replaces native `HumanMessage`; buffered SSE instead of incremental delivery | Single Flex plan/region historical check; no persistence or authenticated thread ownership |
| `calculator-tools` | [Quickstart calculator](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-quickstart-graph-py.mdx) (`e54c90a`) | Anthropic `claude-sonnet-4-6` / stateless | unverified | None for original Anthropic execution; substituted-model published `0.17.0` installed handlers pass on minimum/current (2026-12-07). Deterministic fake-model parity in `tests/test_shared_parity.py` and both CI rosters | Model substituted with deterministic fake in the parity and CI lanes; interactive driver removed | Original provider unverified pending authorized Anthropic credentials; fake-model test is not provider parity |
| `conversation-postgres` | [Add memory (Postgres sync)](https://github.com/langchain-ai/docs/blob/15c95b5f33287dff462acb53e1f34aaed69d5c21/src/oss/langgraph/add-memory.mdx) (`15c95b5`) | Anthropic `claude-haiku-4-5-20251001` / `PostgresSaver` | blocked | None for original Postgres/Anthropic run; separate adaptation with fake model and Azure Blob checkpointer exists | Model replaced with deterministic fake; backend replaced with Azure Blob Saver; `stream_events` replaced with invoke | Blocked: no configured PostgreSQL service or authorized Anthropic access; adaptation does not establish Postgres parity |
| `interrupt-resume` | [Interrupts approval](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-interrupts-approval-py.mdx) (`e54c90a`) | None / `InMemorySaver` | local-host verified | Published `0.17.0`: installed handlers on minimum/current (2026-12-07). Historical candidate `0.16.0`: invoke/`command.resume` and buffered Core Tools on the exact declared floor, resolver-selected minimum and current; v1 streams everywhere, v2 on current (2026-12-05 UTC); [contract split](testing.md#interrupt-contract-split-1160) | Interactive driver removed; explicit HTTP `command.resume`; scoped ID normalization; upstream v3 events are a separate selection | Upstream v3 events blocked where `stream_events` is absent (separate selection, nonzero when requested); hosted HTTP v3 unsupported; v2 rejected on minimum; returned thread metadata/replay not verified; local-host evidence remains candidate-only; Azure not run |
| `functional-task` | [Functional API task](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-functional-api-overview-task-py.mdx) (`e54c90a`) | None / `InMemorySaver` | local-host verified | Published `0.17.0`: installed handlers on minimum/current (2026-12-07). Historical candidate `0.16.0` from runtime `c84fd9c`: installed-handler/Core Tools invoke and scalar/null streams on minimum `1.0.0` (v1) and current `1.2.25` (output versions 1 and 2), 2026-12-04 UTC; [artifact record](testing-functional-task.md#stream-artifact-follow-up) | Entrypoint registered directly with opt-in `native_json=True`; scalar JSON payload; full type-sensitive stream comparison | Opt-in required; minimum v2 rejected; completed same-thread continuation only, no hosted historical replay/task-write inspection; local-host evidence remains candidate-only; Azure not run |
| `streaming-updates` | [Streaming graph](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langgraph/streaming.mdx#L185-L213) and [updates loop](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langgraph/streaming.mdx#L252-L272) (`e54c90a`) | None (deterministic string nodes) / stateless | local-host verified | Published `0.17.0`: installed handlers on minimum/current (2026-12-07). [Historical candidate 0.16.0 installed handlers and both Core Tools transports](testing.md#streaming-and-send-candidate-evidence-2026-12-05) (2026-12-05): current 1.2.25 v2 passes; minimum 1.0.0 v2 blocked with separate v1 delivery. Published 0.14.2 handlers and both hosts passed the distinct v1 contract | Upstream loop moved to probe; registered under `LangGraphApp` and `StreamingLangGraphApp`; supplemental nested messages/tool-call chunks use a fake model | Local only; no Azure evidence. Published v1 never substitutes for candidate v2; no original-provider tokens or HTTP v3 support |
| `parallel-send` | [Send fan-out/fan-in](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-graph-api-send-command-send-py.mdx) (`e54c90a`) | None (deterministic `joke_map`) / stateless | local-host verified | Published `0.17.0`: installed handlers on minimum/current (2026-12-07). Historical candidate 0.16.0 and published 0.14.2 installed handlers and buffered Core Tools on LangGraph 1.0.0 and 1.2.25; both CI rosters include Send | Unchanged pinned graph registered under `LangGraphApp` and invoked with JSON input | Causal phases and reducer membership, not sibling completion order; no nested Send graph or Azure evidence |

## Adoption Scenario Matrix

| Scenario / API | Pinned upstream source | Original model / backend | Original scenario status | Execution evidence | Hosted differences / substitutions | Blocker / limit |
| --- | --- | --- | --- | --- | --- | --- |
| `langchain-create-agent` | [Basic weather quickstart](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langchain/quickstart.mdx) (`e54c90a`) | OpenAI `gpt-6.1-sol` / stateless | substituted-partial | Installed-wheel handler and local Core Tools for the basic probe; separate [context/middleware/structured-output evidence](#langchain-adoption-langchain-create-agent) on LangChain `1.5.2` / LangGraph `1.2.24` | Deterministic state-aware fake model; original construction/tool/prompt retained | Basic probe has no context; supplemental context evidence is not minimum-lane, provider, incremental-delivery or Azure certification. No multi-mode or resume claim; separate from aggregate roster |
| `deep-agents-quickstart` | [Research quickstart](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/deepagents/quickstart.mdx) (`e54c90a`) | OpenAI `gpt-6.1-sol`, Tavily / default state backend | substituted-partial | Current optional lane installed-wheel handlers and Core Tools; minimum blocked before execution | Fake model/search client, explicit StateBackend; original factory/search signature/prompt retained | No original-provider execution, runtime context, multi stream modes, stream resume or subagents claimed |

## Detailed Scenario Records

### Deep Agents adoption (`deep-agents-quickstart`)

- **Upstream source**: [Quickstart](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/deepagents/quickstart.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`; its Tavily search, Python OpenAI construction and invoke fences are retained in `scripts/upstream_baselines/deep_agents.txt`.
- **License**: MIT, Copyright (c) 2025 LangChain; adjacent `deep_agents.LICENSE` retains the notice.
- **Status on main**: **substituted-partial**, a separate adoption case, not a seven-case aggregate or CI roster addition.
- **Verified scope**: Candidate `0.16.0` built at base `851a900`, Python `3.11.15`, direct versus installed-wheel handler and Core Tools `4.8.0`/Azurite `3.35.0`. One synthetic research input exercises search, `write_file`, `read_file`, final response copied from readback, complete messages/file state and ordered buffered values. Direct and handler share the compiled graph; the host worker constructs another from the same pinned loader. Generated message IDs and validated file timestamps alone are normalized; tool IDs, contents, paths and other state remain compared.
- **Dependency lanes**: Deep Agents `0.7.44`, LangChain `1.5.2`, LangGraph `1.2.25`, core `1.9.0`, prebuilt `1.1.3`, SDK `0.4.14`, checkpoint `4.3.2`, Pydantic `2.14.4`, Azure Functions `1.26.0`, LangSmith `0.16.8`. Current Deep Agents requires LangGraph `>=1.2.24,<2` and cannot resolve on `1.0.0`. Older Deep Agents `0.2.8`/LangChain `1.0.2` resolves there but cannot import `langgraph.types.Overwrite`; no minimum parity. Optional dependencies never change base floors.
- **Substitution and limits**: Replace model keyword with `ResearchModel`, Tavily client with deterministic `OfflineSearch`, add explicit `StateBackend`; preserve upstream factory/search/prompt, omit demo invoke/print from construction. No real credentials or external calls; provider SDKs installed transitively are never initialized. Files live only in graph state; no host filesystem backend, shell or sandbox. Only observed file-tool middleware behavior is covered, not planning, skills, summarization, subagent/task namespaces, checkpoints or restart. Explicitly no original-provider execution, runtime context, multi stream modes or stream resume claim; no Azure or incremental delivery evidence.
- **Reproduction and evidence**: [Deep Agents testing record](testing.md#deep-agents-research-adoption-probe), including exact wheel/hash, pins, failure evidence, safety guards and CLI invalidation negatives. Optional tests skip when Deep Agents is absent.

### LangChain adoption (`langchain-create-agent`)

- **Upstream source**: [Quickstart, Build a basic agent, Python OpenAI fence](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langchain/quickstart.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT, Copyright (c) 2025 LangChain; retained source and notice in `scripts/upstream_baselines/langchain_create_agent.*`.
- **Status on main**: **substituted-partial**, separately recorded in manifest `adoption_cases`, not part of the seven-case aggregate or its CI parity gate roster.
- **Verified scope**: Candidate wheel `0.16.0` built at base `e9b9aea`, Python `3.11.15`, installed-wheel registered handlers and authenticated Core Tools `4.8.0` local hosts with Azurite `3.35.0` on 2026-12-04. Direct and registered-handler execution share one compiled agent instance; the Core Tools worker compiles its own instance from the same pinned fixture and substituted-model loader. Direct `agent.invoke` and `agent.stream(stream_mode="values")` match complete normalized messages/tool arguments/results/linkage, including a no-context/no-tool control. Native values and iterator exhaustion map to comparison `data`/`end` events; hosted events are parsed from buffered SSE. Native execution is not SSE. Generated message IDs alone are normalized; tool-call IDs are compared.
- **Dependency lanes**: Current LangChain `1.5.2`, LangGraph `1.2.25`, core `1.8.4`, prebuilt `1.1.3`, SDK `0.4.14`, checkpoint `4.3.2`; minimum LangGraph probe uses LangChain `1.0.0`, LangGraph `1.0.0`, core `1.0.0`, prebuilt `1.0.8`, SDK `0.2.15`, checkpoint `2.1.2`. Both use Azure Functions `1.26.0`, Pydantic `2.14.4`, LangSmith `0.16.8`. This is not all-package-floor certification. LangChain `1.5.2` cannot resolve with LangGraph `1.0.0` because it requires `>=1.2.12,<1.3.0`. Base floors are unchanged and LangChain remains optional for end users.
- **Substitution and limits**: Original `openai:gpt-6.1-sol` initialization is replaced by a deterministic `WeatherModel`; original tool, system prompt and agent construction are retained. The original demo invoke and `.content_blocks` print are omitted from construction; the probe invokes the weather input but omits that print. The final fake response reads the actual tool result, not a second canned weather answer. No original-provider execution, credentials, Azure, middleware, structured output, persistence, runtime context (#1162), multi-mode streams (#1163), stream resume (#1164), or incremental delivery claim. The chosen basic source contains no middleware or structured response schema. The former standalone `tool_calling_agent` and its distinct OpenAPI coverage are preserved as a graph in `examples/azure_openai_agent`.
- **Runtime context, middleware and structured output (handler level, supplemental)**: A separate `create_agent` with `context_schema`, a tool that reads `ToolRuntime.context`, a `dynamic_prompt` middleware that reads the same context, and `response_format=ToolStrategy(...)` was registered with a server-owned `context_factory` and run directly and through the registered invoke handler on LangChain `1.5.2` / LangGraph `1.2.24` (Python `3.11`). Complete normalized messages and the structured response match the direct run; the tool and the middleware both observed the factory's context. A `context` field in the HTTP body is rejected (422), and registering without a factory fails as upstream does with no context (the handler returns the sanitized 500). Covered by `test_agent_runtime_context_middleware_and_structured_output_match_direct`; the model is a scripted substitution, not a provider. The buffered stream route is covered in the same test (final state, structured response and terminal event equal the invoke). **Local Core Tools host (2026-12-08, Core Tools `4.8.0`, Python `3.11`, LangChain `1.5.2`, LangGraph `1.2.24`, scratch app importing the same agent, not committed):** with `LangGraphApp` the host's invoke and buffered stream both returned the context-derived tool output and structured response `{"answer": "You help ada.|ada"}` and ended with the terminal event; with `StreamingLangGraphApp` (requires `PYTHON_ENABLE_INIT_INDEXING=true`) the true-stream route did the same, and `context` in the HTTP body was rejected (422) on both. Local, unauthenticated host only; these runs do not measure incremental delivery (the fake model is instantaneous) and are not Azure evidence. Not claimed: minimum-version lanes (LangChain `1.5.2` needs LangGraph `>=1.2.12`), checkpointed multi-turn state, other middleware kinds, original-provider execution.
- **Reproduction and evidence**: [Testing guide](testing.md#langchain-create-agent-no-context-adoption-probe); optional imports skip cleanly in base dependency lanes. Corrupted hosted arguments, result, tool-call linkage, control and terminal events must fail. Original-provider integration pin/acceptance remains pending; offline requirements do not install `langchain-openai`.

### Basic StateGraph (`basic-stategraph`)

- **Upstream source**: [LangChain Define and update state guide](https://github.com/langchain-ai/docs/blob/42bc913ad89c7f288667184ae9fc485d9fa28023/src/snippets/code-samples/langgraph-graph-api-state-define-py.mdx), revision `42bc913ad89c7f288667184ae9fc485d9fa28023`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: A single-node StateGraph (`node`) with `State(messages=..., extra_field=...)` that appends a greeting message and sets `extra_field` to 10.
- **Status on main**: **Azure verified** (historical published 0.14.2 on Flex Consumption).

#### Original versus Hosted Wiring Diff

```python
# Original upstream invocation
from langchain.messages import AnyMessage, AIMessage
from typing_extensions import TypedDict
from langgraph.graph import StateGraph


class State(TypedDict):
    messages: list[AnyMessage]
    extra_field: int


def node(state: State):
    messages = state["messages"]
    new_message = AIMessage("Hello!")
    return {"messages": messages + [new_message], "extra_field": 10}


builder = StateGraph(State)
builder.add_node(node)
builder.set_entry_point("node")
graph = builder.compile()

# Upstream baseline run
from langchain.messages import HumanMessage

result = graph.invoke({"messages": [HumanMessage("Hi")]})
# Returns: {"messages": [HumanMessage("Hi"), AIMessage("Hello!")], "extra_field": 10}

# Hosted registration and invocation in examples/official_langgraph_basic
from azure_functions_langgraph import LangGraphApp
from upstream_graph import graph

langgraph_app = LangGraphApp()
langgraph_app.register(graph=graph, name="official_basic")
app = langgraph_app.function_app

# HTTP client POST /api/graphs/official_basic/invoke
# Body: {"input": {"messages": [{"role": "human", "content": "Hi"}]}}
# Response: {"output": {"messages": [...], "extra_field": 10}}
```

#### Reproducible Validation Commands

```bash
# Unit test for basic example
make test

# Candidate example certification (requires built wheel)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS='--examples official_langgraph_basic'

# Candidate local Core Tools host check (requires Azure Functions Core Tools and Azurite)
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS='--examples official_langgraph_basic --local-host'
```

- **Recorded evidence**:
  - Local wheel evidence (2026-11-25): Python `3.11.15`, published adapter PyPI `0.14.2`, candidate wheel `0.14.2`, Core Tools `4.8.0`, Azurite `3.35.0`, `azure-functions==1.26.0`, `langgraph==1.2.24`, `langchain==1.5.2`, `langchain-core==1.8.4`, `langgraph-checkpoint==4.3.2`; documented in [`examples/official_langgraph_basic/README.md`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/official_langgraph_basic/README.md#current-local-wheel-evidence-2026-11-25).
  - Historical Azure run (2026-11-26): Flex Consumption, Python `3.11`, `koreacentral`, published `0.14.2` pinned in requirements; exact deployed package versions were not printed by the remote build log; documented in [`examples/official_langgraph_basic/README.md`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/official_langgraph_basic/README.md#azure-re-verification-2026-11-26).
- **Limitations**: HTTP input uses message dicts rather than `HumanMessage` objects. Stream route returns buffered SSE rather than incremental token delivery. Single Flex plan and region deployment was a one-off manual run, not a release gate.

---

### Calculator Tools (`calculator-tools`)

- **Upstream source**: [LangChain Quickstart, Graph API calculator](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-quickstart-graph-py.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: An agent with Anthropic Claude calling `add`, `multiply`, and `divide` tools in a conditional loop.
- **Status on main**: **unverified** for original Anthropic execution. Offline fake-model test is `substituted-partial`.

#### Original versus Hosted Wiring Diff

```python
# Original upstream setup
import operator
from typing import Annotated
from langchain.chat_models import init_chat_model
from langchain.messages import AnyMessage, HumanMessage
from langgraph.graph import StateGraph
from typing_extensions import TypedDict


class MessagesState(TypedDict):
    messages: Annotated[list[AnyMessage], operator.add]
    llm_calls: int


model = init_chat_model("claude-sonnet-4-6", temperature=0)
# agent is compiled with tools and model...
result = agent.invoke({"messages": [HumanMessage(content="Add 3 and 4.")]})

# Test adaptation with deterministic fake model (substituted-partial)
from scripts.upstream_baselines.calculator_model import CalculatorModel

fake_model = CalculatorModel()
# Graph topology and tool definitions remain unchanged; model call is scripted.
```

#### Reproducible Validation Commands

```bash
# Run fake-model tool loop verification offline
make test

# Run local parity check for calculator (fake model only)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS='--parity --examples official_langgraph_calculator'
```

- **Recorded evidence**: `tests/test_shared_parity.py` tests tool call routing and normalization against a scripted fake model. `official_langgraph_calculator` is also in the published and candidate CI rosters on both dependency lanes (installed handlers only, fake model; not local-host, provider or Azure evidence).
- **Blockers**: Original execution requires configured Anthropic credentials and network access. Fake-model execution is regression evidence for the tool loop, not original provider parity.

---

### Conversation Memory with Postgres (`conversation-postgres`)

- **Upstream source**: [LangChain Add memory, Postgres checkpointer](https://github.com/langchain-ai/docs/blob/15c95b5f33287dff462acb53e1f34aaed69d5c21/src/oss/langgraph/add-memory.mdx), revision `15c95b5f33287dff462acb53e1f34aaed69d5c21`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: Stateful chat recalling previous turns on the same thread using `PostgresSaver` and Anthropic model.
- **Status on main**: **blocked** for original Postgres and Anthropic execution.

#### Original versus Hosted Adaptation Diff

```python
# Original upstream setup
from langgraph.checkpoint.postgres import PostgresSaver

with PostgresSaver.from_conn_string(DB_URI) as checkpointer:
    checkpointer.setup()
    graph = builder.compile(checkpointer=checkpointer)
    # Stream events v3 loop inside open database context...

# Separate adaptation in examples/official_langgraph_conversation
from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver

# Uses Azure Blob checkpointer instead of PostgresSaver
# Uses deterministic fake chat model instead of Anthropic
# Uses standard invoke route instead of stream_events v3
```

#### Reproducible Validation Commands

```bash
# Unit test for the conversation adaptation (uses InMemorySaver)
make test

# Candidate check for the Blob checkpointer adaptation on local Azurite (requires Core Tools and Azurite)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS='--examples official_langgraph_conversation --local-host'
```

- **Recorded evidence**: Unit test `tests/test_official_langgraph_conversation_example.py` validates graph structure with `InMemorySaver`. [`examples/official_langgraph_conversation/README.md`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/official_langgraph_conversation/README.md) records local Azurite checks (`--local-host`) and a one-off Azure run for the Azure Blob adaptation.
- **Blockers**: Original execution is blocked pending a dedicated PostgreSQL service fixture and authorized Anthropic credentials. The existing Blob adaptation changes the model, storage backend, and streaming protocol, so it cannot serve as original Postgres parity evidence.

---

### Interrupt and Resume (`interrupt-resume`)

- **Upstream source**: [LangChain Interrupts approval example](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-interrupts-approval-py.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: Graph pauses at an approval interrupt; resumes with `Command(resume=True)` or `Command(resume=False)` on the same thread.
- **Status on main**: **local-host verified** for the invoke/`command.resume` contract (candidate `0.16.0`) and for the separate per-version stream contract; upstream v3 events are a separate selection, blocked where `stream_events` is absent, and hosted HTTP v3 is unsupported.

#### Original versus Hosted Comparison

| Contract | Native original graph | Registered handler on main |
| --- | --- | --- |
| Interrupt payload | Structured question and details dict | Encoded as `{"value": ..., "id": ...}` under `output.__interrupt__` (v1) or `output.interrupts` (with `"version": "v2"` on LangGraph 1.1+) |
| Resume decision | `Command(resume=True)` approves; False rejects on a separate thread | POST `/api/graphs/{name}/invoke` with `{"command": {"resume": true}, "config": {"configurable": {"thread_id": "approval-123"}}}` (or `false` to reject) |
| Missing resume | `Command()` raises upstream `UnboundLocalError` on LangGraph 1.2.25 | Missing input/command, null resume, or extra command keys return sanitized HTTP 422 |
| Event API | `stream_events(version="v3")` initial and resumed streams | No native HTTP route for v3 stream events; invoke response returns structured interrupt state |

#### Reproducible Validation Commands

```bash
# Run local interrupt and resume parity test suite
make test

# Run parity certifier (compares registered handler against native baseline)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/interrupt-handler-rerun.XXXXXX) || exit 1
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --examples official_langgraph_interrupt --output-dir $OUTPUT_ROOT"
```

- **Recorded evidence**: Registered-handler structured interrupt and resume tests in `tests/test_parity_interrupt_resume.py` and `scripts/parity_cases/interrupt_resume.py`; documented in [`docs/testing.md`](testing.md#official-interrupt-and-resume-local-findings) with environment Python `3.11.15`, LangGraph `1.2.25`, and checkpoint `4.3.2`. The test suite exercises initial interrupt pausing with structured value and per-execution checkpoint-stable id, state inspection on paused threads, resume to approved and rejected branches on isolated threads, and re-entry verification.
- **Candidate local-host evidence**: On 2026-12-04, `make build` on main `ec1f614` produced candidate `0.16.0`; native/installed-handler/Core Tools comparisons passed on current LangGraph `1.2.25`. The minimum `1.0.0` run emitted blocked reports with incomplete comparisons and the aggregate exited nonzero, because the native v3 driver is unavailable. Exact wheel digest, environments, fingerprints, commands and corruption checks are recorded in [the testing guide](testing.md#official-interrupt-and-resume-local-findings). No policy exception or roster promotion was made; [#1160](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1160) tracks the minimum-driver boundary.
- **Minimum-driver follow-up**: The #1160 harness rerun used candidate `0.16.0` built at base `a38defa`. Both minimum transports passed separately labeled `diagnostics.legacy_invoke`, while the exact unsupported-v3 observation, incomplete v3 comparisons and nonzero aggregate remained. Current `1.2.25` passed the original driver comparison. See [the testing guide](testing.md#official-interrupt-and-resume-local-findings) for versions, wheel digest and scope. No policy exception or roster promotion was added.
- **Stream artifact follow-up**: Candidate `0.16.0` from runtime `c84fd9c` passed installed-handler and buffered Core Tools output versions 1 and 2 on current and legacy v1 on minimum. Both decisions and zero use ID-map resume on the same version-specific thread with a fresh pending checkpoint per decision. Full frames, structured prompt, per-execution checkpoint-stable ID and pending/final state are compared. After missing/malformed commands reject on supported v1, pending values/next/interrupt ID match; checkpoint IDs and intermediate writes are not inspected. Staged denied-thread resume rejects. Minimum v2 is rejected and requested v3 stays blocked; no substitution or roster promotion. [Exact artifact and scope](testing.md#official-interrupt-and-resume-local-findings).
- **Limitations**: Local-host status applies to the candidate wheel only; the published `0.17.0` wheel was verified at installed-handler level only; upstream v3 event evidence exists only where the driver is present (current). The hosted probe copies the requested thread ID into its observation; it does not compare the returned thread identity or exercise historical replay. Interrupt IDs are verified against each execution's own checkpoint rather than compared across native and hosted runs. State comparisons cover values/next and now require successful HTTP status. No native HTTP routes exist for v3 `stream_events` or checkpoint history. Process-local `InMemorySaver` lifetime only; no Durable host-restart or exactly-once certification. Azure deployment is not covered.

---

### Functional API Task (`functional-task`)

- **Upstream source**: [LangChain Functional API overview](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-functional-api-overview-task-py.mdx) and [task-exec snippet](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-functional-api-overview-task-exec-py.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: Workflow defined with `@entrypoint` and `@task` accepting scalar integer 3 and returning 6 (separate repository probe exercises input replay on null).
- **Status on main**: **local-host verified** on minimum and current LangGraph.

#### Original versus Hosted Comparison

| Probe | Native workflow | Hosted HTTP on main with `native_json=True` |
| --- | --- | --- |
| Invoke scalar `3` | Returns `6` | HTTP 200, `output=6` |
| Continuation with null input | Returns `6` | HTTP 200, passes `None` on same thread and returns completed result `6` |
| State inspection | Scalar `6` | HTTP 200, `values=6` preserved in state response |
| Invalid / missing envelope | Raises error / requires input | Returns HTTP 422 when neither key or both `input` and `command` keys are supplied |

#### Reproducible Validation Commands

```bash
# Run Functional API parity test suite
make test

# Run local parity certifier (compares registered handler with native_json=True)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/functional-handler-rerun.XXXXXX) || exit 1
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --examples official_langgraph_functional --output-dir $OUTPUT_ROOT"
```

- **Recorded evidence**: Registered-handler scalar invoke and continuation tests in `tests/test_parity_functional_task.py` and `scripts/parity_cases/functional_task.py`; documented in [`docs/testing-functional-task.md`](testing-functional-task.md) with environment Python `3.11.15`, LangGraph `1.2.25`, and checkpoint `4.3.2`. Testing validates scalar integer input `3` returning `6`, scalar state preservation `values=6`, and explicit null on the same thread returning `6`.
- **Candidate local-host evidence**: Candidate `0.16.0` built from main `ec1f614` passed native/installed-handler/Core Tools scalar invoke, state, completed continuation and invalid-envelope comparisons on 2026-12-04 with minimum LangGraph `1.0.0` and current `1.2.25`. See [wheel identity, resolved environments and commands](testing-functional-task.md#candidate-local-host-evidence-2026-12-04). The combined minimum command still failed because interrupt/resume was blocked, not because Functional API failed. Neither case was added to the CI roster by this evidence-only change.
- **Stream artifact follow-up**: Candidate `0.16.0` from runtime `c84fd9c` passed installed-handler and buffered Core Tools invoke plus type-sensitive scalar/null stream comparison on current `1.2.25` (output versions 1 and 2) and minimum `1.0.0` (legacy v1; v2 rejection only). [Exact wheel and dependencies](testing-functional-task.md#stream-artifact-follow-up). This justified the initial candidate roster addition under #1111; the later [published 0.17.0 handler verification](#current-published-wheel-status) promoted the case to the published roster.
- **Limitations**: Default registrations require dictionary input; Functional API scalar input requires registering with opt-in `native_json=True`. Local-host evidence applies to the candidate wheel only; published `0.17.0` was verified at installed-handler level. No Azure deployment is claimed. Hosted comparisons cover scalar invoke output, saved state values, completed same-thread null continuation and invalid-envelope rejection. Task writes and historical replay via `checkpoint_id` are inspected only by the native baseline, not through the host. The selected workflow has no interrupt; interrupt/resume is not applicable. In-memory state does not establish restart recovery. Azure deployment is not covered.

---

### Streaming Updates (`streaming-updates`)

- **Upstream source**: [LangChain Streaming guide graph definition](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langgraph/streaming.mdx#L185-L213) and [updates loop](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/oss/langgraph/streaming.mdx#L252-L272), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: Deterministic two-node graph (`refine_topic -> generate_joke`) streamed with `stream_mode="updates", version="v2"`.
- **Status on main**: **local-host verified** for both buffered SSE and true HTTP streaming under local Azure Functions Core Tools.

#### Original versus Hosted Framing

| Surface | Streamed payload | Transport |
| --- | --- | --- |
| Native `graph.stream` | Ordered `StreamPart` dicts: `refine_topic` then `generate_joke` | Python iterator |
| Classic `LangGraphApp` | SSE frames: `event: data` with update payloads, followed by `event: end` with `{}` | Buffered SSE |
| `StreamingLangGraphApp` | Same SSE framing flushed incrementally before graph completion (verified via delivery gate probe) | True HTTP streaming |

#### Reproducible Validation Commands

```bash
# Run offline streaming parity tests
make test

# Run local host verification for streaming updates (Core Tools 4.8.0, candidate wheel)
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/streaming-parity-rerun.XXXXXX) || exit 1
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --examples official_langgraph_streaming --local-host --host-port 17571 --storage-port 18500 --output-dir $OUTPUT_ROOT"
```

- **Recorded evidence**: Candidate wheel `0.15.0`, Python `3.11.15`, Core Tools `4.8.0`, Azurite `3.35.0` on 2026-12-03; documented in [`docs/testing-streaming-parity.md`](testing-streaming-parity.md). A separate callback gate held the second node during test execution to verify causal arrival of the first chunk before the second executed.
- **Limitations**: Azure cloud hosting is not covered. Version v3 event streaming is rejected. Token-by-token LLM streaming was not exercised by this deterministic scenario; the adapter accepts `stream_mode="messages"` separately.

#### Native multi-mode extension (2026-12-04)

The pinned official graph remains unchanged. The existing runner now also stages
a supplemental nested graph with a deterministic `FakeListChatModel`: it compares
updates+custom, updates+custom+messages with subgraphs, a one-element list with
explicit `subgraphs: false`, and single-mode messages with subgraphs. This is
fake-model adapter evidence, not a real provider or LangChain agent certification.
Direct sync/async and corresponding registered classic/ASGI handlers compare full
event traces; only generated UUIDs are normalized, retaining namespace depth,
node names, message content/metadata and event order. Corrupting namespace,
message content, custom data or ordering fails comparison.

Verified dependencies: minimum LangGraph **1.0.0**, langchain-core **0.3.67**,
Pydantic **2.7.4** (classic handlers, implicit v1, no optional extras); current
LangGraph **1.2.25**, langchain-core **1.9.0**, Pydantic **2.14.4** (classic and
true-streaming sync/async handlers, implicit/explicit v1 and v2). Installed-wheel
candidate **0.16.0** passed buffered and true-streaming Core Tools **4.8.0** /
Azurite **3.35.0**, Python **3.11.15**, on current dependencies. The callback
delivery gate verified arrival before completion only for true streaming.
The harness stopped its owned process groups and removed temporary keys/logs/storage.

The original v2 baseline remains blocked on 1.0.0; supplemental implicit-v1
success does not replace that blocker or change the parity gate roster/policy.
`tools` is admitted on 1.2.25 and rejected on 1.0.0; no exhaustive semantic trace
claim is made for tools/debug/checkpoints/tasks. That multi-mode extension alone
added no cloud, stream resume, arbitrary stream JSON input, or event-stream v3
support; stream input/resume is verified separately above. See
[wire migration](usage.md#stream-migration).

#### Candidate streaming completion (2026-12-05)

The newer run on base `c84fd9c`, candidate **0.16.0**, verifies installed handlers
and buffered/true Core Tools on both **1.0.0** and **1.2.25**. Minimum uses
implicit and explicit **v1** supplemental comparisons and a separately labeled
v1 delivery probe; official updates/v2 stays blocked with its exact legacy-envelope
probe. Current compares implicit, version 1 and version 2. Candidate aggregation now requires the
supplemental results and validates every requested host file even when v2 is blocked.
Published CI retains the old baseline contract, without claiming candidate modes.
See [wheel digest, dependency inventories and reproduction](testing.md#streaming-and-send-candidate-evidence-2026-12-05).

Upstream **v3** is evaluated separately: 1.0.0 raises `NotImplementedError`;
1.2.25 emits three `values` protocol events with the expected final topic/joke.
Its [typed event projections](https://docs.langchain.com/oss/python/langgraph/event-streaming)
are a different client contract from `stream(version="v2")`. HTTP v3 is
**unsupported**, with 422 rejection, not projected onto SSE. Message evidence uses
a deterministic fake model, including split tool-call arguments and call IDs;
provider streaming and tool execution are not certified. The
delivery gate concerns first-update arrival, not token timing. No Azure evidence.

---

### Parallel Send Routing (`parallel-send`)

- **Upstream source**: [LangChain Send API guide](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-graph-api-send-command-send-py.mdx), revision `e54c90a1e8f39064161d9ccffe17eda0e5585d40`.
- **License**: MIT. Copyright (c) 2025 LangChain.
- **Original contract**: Graph fans out multiple tasks via `Send("generate_joke", {"subject": s})` for each generated subject, aggregating joke strings through an `operator.add` reducer before returning a fixed selected joke ("penguins").
- **Status on main**: **local-host verified** on both recorded candidate LangGraph lanes.

#### Original versus Hosted Comparison

```python
# Upstream graph setup
import operator
from typing_extensions import Annotated, TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send


class OverallState(TypedDict):
    topic: str
    subjects: list[str]
    jokes: Annotated[list[str], operator.add]
    best_selected_joke: str


# ... nodes generate_topics, generate_joke, continue_to_jokes, best_joke ...
# builder.add_conditional_edges("generate_topics", continue_to_jokes, ["generate_joke"])
graph = builder.compile()

# Hosted registration and invocation in parity harness
from azure_functions_langgraph import LangGraphApp

langgraph_app = LangGraphApp()
langgraph_app.register(graph=graph, name="parallel_send")

# Shared registered-handler and installed-wheel Core Tools comparison
# POST /api/graphs/parallel_send/invoke
# Body: {"input": {"topic": "jokes"}}
# Response: {"output": {"topic": "jokes", "subjects": [...], "jokes": [...], "best_selected_joke": "penguins"}}

# POST /api/graphs/parallel_send/stream
# Body: {"input": {"topic": "jokes"}, "stream_mode": "values"}
# Returns buffered SSE: event: data frames with intermediate values, then event: end with {}
```

#### Reproducible Validation Commands

```bash
# Run standalone parallel Send parity tests
make test
make certify-examples-candidate WHEEL=/absolute/path/to/candidate.whl \
  CERTIFY_ARGS='--parity --dependencies current --examples official_langgraph_parallel --local-host --host-port 23781 --storage-port 23880 --output-dir /path/to/fresh/evidence'
```

- **Recorded evidence**: `tests/test_parity_parallel_send.py` and `scripts/parity_cases/parallel_send.py` compare native LangGraph execution and registered-handler endpoints. The test suite exercises invoke output, intermediate `values` execution states (initial input, generated subjects, the reduced state containing all three jokes, and the final selector), and causal ordering across the `updates` stream (`generate_topics` followed by three distinct `generate_joke` contributions, then `best_joke`). Upstream source code is retained unchanged in `scripts/upstream_baselines/parallel_send.txt` with its license notice in `scripts/upstream_baselines/parallel_send.LICENSE`.
- **Candidate local-host evidence**: Candidate 0.16.0 on base `c84fd9c` passed installed-handler and buffered Core Tools comparisons on LangGraph 1.0.0 and 1.2.25. Exact wheel digest and versions are in [the testing guide](testing.md#streaming-and-send-candidate-evidence-2026-12-05). All seven comparisons, fingerprints and pinned fixture digest are required by the shared report. Send joins both dependency lanes in the published/candidate CI handler roster; no new published-wheel run is claimed here.
- **Limitations**: No checkpointer persistence, sibling completion ordering, wall-clock parallel overlap or Azure claim. Nested namespace evidence is the existing streaming fake-model fixture, not a modified Send graph. The original fixed selector remains unchanged.

## Evidence Hierarchy and Verification Boundaries

Different tests establish different claims. Mocked tests do not prove local host behavior, and local host tests do not prove Azure cloud behavior.

| Level | Proves | Does not prove | Typical command |
| --- | --- | --- | --- |
| Mocked app contracts | Route dispatch, validation, response format | Real graph execution or storage semantics | `make test` |
| Registered handler probe | In-memory execution of compiled graph via handler | Azure Functions worker serialization or HTTP transport | `make test` |
| Local Functions Core Tools host | Real Functions host process, worker serialization, HTTP status | Cloud networking, Managed Identity, production scale | `make host-smoke`, `--local-host` parity lanes |
| Real Azure deployment | Live cloud execution on a specific Azure plan | Other plans, unexercised routes, unverified versions | `.github/workflows/e2e-azure.yml` release gate (deployed endpoints: `make e2e-azure`) |
