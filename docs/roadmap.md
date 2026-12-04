# Roadmap

> **Canonical tracker:** [#410: adoption-first rolling roadmap](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410).
> Follow that issue for live priority and dependency decisions. Last synced:
> **2026-12-04**. Earlier completed phases and historical evidence remain in
> [the previous roadmap](https://github.com/yeongseon/azure-functions-langgraph-python/blob/c8c4f91ca969f4ac722757984b43c8ac18e299e2/docs/roadmap.md).

The product is a thin Azure Functions deployment adapter for existing LangGraph
Python graphs and Functional API entrypoints. LangChain and Deep Agents graphs
are adoption targets, not separate runtimes or a claim of universal support.
Keep the rolling 0.x line, existing package name and documented support tiers.

## Current status (2026-12-04)

Native invoke, async invocation, buffered SSE, opt-in true streaming, checkpoint
integration, Platform compatibility, Service Bus and Durable execution have
shipped at their declared tiers. Shipped capability is not the same as complete
upstream API or cloud compatibility. The [upstream compatibility matrix](upstream-compatibility.md)
records the seven selected scenarios, exact evidence and known gaps.

Candidate wheel 0.16.0 has recorded Functional API local-host parity on the
minimum and current LangGraph lanes and interrupt/resume parity on the current
lane. Minimum-version interrupt evidence remains blocked by the upstream v3
driver; see the [Functional API evidence](testing-functional-task.md) and
[interrupt evidence](testing.md#official-interrupt-and-resume-local-findings).
These are not new PyPI or real-Azure certification claims.

The earlier Azure Functions SDK 2.x issue [#350](https://github.com/yeongseon/azure-functions-langgraph-python/issues/350)
is closed. Its optional Flex Consumption / Python 3.13 lane passed on
2026-11-05 for the **native routes only**
([run 41959779590](https://github.com/yeongseon/azure-functions-langgraph-python/actions/runs/41959779590)); it is not a release gate.
Platform routes, true streaming and the two-app lock are not certified by that
run. See the [finite compatibility policy](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/COMPATIBILITY.md).

## Guiding principles

1. Upstream graph behavior first: compare original and hosted execution, not
   merely registration or internal CI success.
2. Use one existing-graph registration path. Fix adapter gaps without rewriting
   official graph logic or creating a second execution framework.
3. Reuse the seven selected official scenarios and focused LangChain/Deep Agents
   probes. Consolidate redundant custom examples; a new standalone app is not a
   requirement for every feature.
4. Keep authorization, checkpoint integrity, required CI, installed-wheel and
   cloud release gates intact. Report blocked or substituted evidence honestly.

## Development sequence

| Workstream | Current implementation order |
| --- | --- |
| Native API | Runtime context [#1162](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1162), multiple stream modes/subgraphs [#1163](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1163), stream JSON/resume [#1164](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1164). Coordinate shared contracts and existing execution helpers. |
| Ecosystem adoption | LangChain [#1165](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1165), then Deep Agents [#1166](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1166); reuse the shared parity runner and existing examples. |
| Upstream evidence | [#1110-#1117 and remaining evidence](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410); complete selected cases, including the minimum interrupt driver [#1160](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1160). Review v3 event semantics separately; do not substitute v2. |
| User onboarding | [#913](https://github.com/yeongseon/azure-functions-langgraph-python/issues/913): one minimal existing-graph path, then optional Azure integrations. |
| Simplification | [#1122](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1122) and [#1135](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1135): actual redundant example/test removal with preserved behavior. |
| Safety and release reliability | Proceed in parallel: [#989](https://github.com/yeongseon/azure-functions-langgraph-python/issues/989) and [#1098](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1098) checkpoint fencing feasibility, [#882](https://github.com/yeongseon/azure-functions-langgraph-python/issues/882) production evidence, [#995](https://github.com/yeongseon/azure-functions-langgraph-python/issues/995) authorization/telemetry and [#382](https://github.com/yeongseon/azure-functions-langgraph-python/issues/382) owner credential cutover. |

The [implementation design](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md#upstream-api-compatibility-design)
defines the intended HTTP contracts and security boundary. The roadmap does not
grant authorization for paid provider or cloud runs, change dependency floors,
or introduce a release commitment.

## Per-surface stability tiers

The [canonical README stability table](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/README.md#stability--rolling-0x-per-surface)
defines Stable, Beta and Experimental for the rolling 0.x line. A package-level
Beta classifier is not a promise that every optional feature is production-ready.

## Expansion checkpoint after Service Bus and Durable

No automatic expansion into new trigger families, a general agent runtime,
full Platform/Store API replication or new checkpointer families. Reconsider a
bounded adapter-owned gap only with evidence of user demand or a supported
contract defect. Keep external-contributor reservations and the independent
repository boundary.

## Success criteria

- Existing upstream graph logic remains unchanged when hosted.
- One clear installation, registration, local invocation and deployment path.
- Verified Native API behavior, including applicable state, tools, interrupt
  and streaming semantics, with evidence scoped to actual artifacts and runtimes.
- A smaller example catalog and proportionate regression suite.
- Documented security, persistence and deployment limits rather than unsupported
  claims of complete compatibility.

See the [tutorial](tutorial-5-min.md), [compatibility matrix](upstream-compatibility.md)
and [live roadmap](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410).
