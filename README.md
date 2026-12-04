# Azure Functions LangGraph

Deploy existing [LangGraph](https://github.com/langchain-ai/langgraph) graphs as
Azure Functions Python v2 HTTP endpoints without writing request wrappers.
This is a deployment adapter, not an agent builder or a replacement for LangGraph.

[![PyPI](https://img.shields.io/pypi/v/azure-functions-langgraph.svg)](https://pypi.org/project/azure-functions-langgraph/)
[![CI](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/ci-test.yml/badge.svg)](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/ci-test.yml)
[![Security](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/security.yml/badge.svg)](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/security.yml)
[![Docs](https://img.shields.io/badge/docs-yeongseon.dev-blue)](https://yeongseon.dev/azure-functions-python/langgraph/)

[한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md)

## Installation

The package supports Python 3.11–3.14. Python 3.15 remains outside the declared
range; see the [installation probe evidence](docs/python-315-probe.md).
Azure Functions hosting support depends on the
selected plan/runtime; see [deployment](docs/deployment.md).

```bash
pip install azure-functions-langgraph
```

A git tag or a GitHub Release alone does not mean that a version is on PyPI; the tagged versions
that have no files there are listed in [release status](docs/release-status.md).

## Quick Start

Save as `function_app.py` in a Functions app with `host.json`:

```python
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from azure_functions_langgraph import LangGraphApp


class State(TypedDict):
    message: str


builder = StateGraph(State)
builder.add_node("echo", lambda state: {"message": state["message"]})
builder.add_edge(START, "echo")
builder.add_edge("echo", END)
app = LangGraphApp()
app.register(builder.compile(), "echo")
func_app = app.function_app
```

Run `func start`, then POST `{"input":{"message":"hello"}}` to
`http://localhost:7071/api/graphs/echo/invoke`; the result is
`{"output":{"message":"hello"}}`. Deployed routes require a function key by
default (see [native endpoint auth levels](docs/configuration.md#native-endpoint-auth-levels)).
Follow the [5-minute tutorial](docs/tutorial-5-min.md) for complete
project files, local setup and deployment. To start from a new Functions project
of your own, the Quickstart's section
[Start from a new Functions project](docs/getting-started.md#start-from-a-new-functions-project)
shows the scaffolding.

For human-in-the-loop graphs, native `/invoke` also accepts
`{"command":{"resume":false},"config":{"configurable":{"thread_id":"conversation-1"}}}`.
Use the interrupted thread and a graph compiled with a checkpointer. Supply exactly
one of `input` or `command`; `input: {"resume": true}` remains ordinary graph state.
Paused runs return HTTP 200 with structured interrupt values and IDs. See
[resuming interrupts](docs/usage.md#resuming-interrupts).

Functional API entrypoints and other non-dictionary graphs can opt in per
registration: `app.register(workflow, "workflow", native_json=True)`.
Invoke accepts any JSON `input` (including explicit null continuation), preserves
scalar/list output as `{"output":6}`, and preserves scalar state values.
The default dictionary contract is unchanged. See
[native JSON inputs and outputs](docs/usage.md#native-json-inputs-and-outputs).

LangChain and Deep Agents produce graphs on the LangGraph runtime. Direct
registration of their agent graphs is an adoption target; see the
[compatibility matrix](docs/upstream-compatibility.md#native-http-api-boundary)
for current limitations and verification status. No separate adapter is planned.

For upstream provenance and separately recorded Azure deployment evidence, see
the [official LangGraph example](examples/official_langgraph_basic/).

Already have a Python v2 Functions app? Register native graph routes with
`app.register_functions(langgraph_app.to_blueprint())` instead of exporting a
second FunctionApp. This additive API is **Experimental**; see
[existing-app composition](docs/usage.md#existing-app-composition-experimental)
and the [HTTP + timer example](examples/existing_function_app/).

## Deploy to Azure (default path)

One path, start to finish: the [**5-minute tutorial**](docs/tutorial-5-min.md):
local invoke, minimal Azure resources, publish, authenticated cloud invoke, cleanup.
Stateless graphs need only the Storage Account Azure Functions itself requires.
Premium, Blob/Table persistence, Platform compatibility, Managed Identity and
distributed locks are **optional** next steps in the
[advanced deployment guide](docs/deployment.md). Cloud steps are not claimed
as certified beyond the stability table below.

## Stability — rolling 0.x, per surface

The package-level classifier is **Beta**, not a promise that every surface is
production-ready. Compatibility decisions follow [CONTRIBUTING.md](CONTRIBUTING.md#breaking-change-classification);
breaking changes remain on the 0.x line under the existing release policy.

| Surface | Tier | Contract |
| --- | --- | --- |
| `LangGraphApp` construction, native invoke/stream/state HTTP endpoints, auth levels | Stable | Preserve supported calls; incompatible changes require explicit classification and migration |
| Checkpoint backends, thread locks, async runtime, `version="v2"`, `RunObserver` | Beta | Shape settled; refinements remain possible before v1.0 |
| Platform compatibility, true HTTP streaming, Service Bus and Durable lifecycle, `LangGraphApp.to_blueprint()` | Experimental | Opt-in; may change between minor releases |

Classic stream routes return **buffered SSE**, not incremental tokens.
`StreamingLangGraphApp` is a separate experimental transport. Function keys
are not user/thread ownership; applications must enforce authorization.
Default locks and Platform thread records are process-local. Shared writers
need explicit distributed storage/locking; see the [production guide](docs/production-guide.md#distributed-deployment)
and [security boundaries](docs/security.md). A Blob lease does not fence checkpoint
writes once it is lost; the opt-in `guard_checkpoint_writes` guard only reduces writes
after the lock *detects* loss and is not fencing ([contract and limits](docs/production-guide.md#opt-in-guard-for-blob-checkpoint-writes-790)).

Choosing the experimental [Platform SDK example](examples/platform_compat_sdk/)?
Read its [SDK adoption checklist](docs/adapter-reference.md#sdk-adoption-checklist)
before deployment: supported operations, separate checkpoint/thread retention,
process-local defaults, scanning searches and unavailable async lifecycle calls.

## Recommended learning path

After the [default path](docs/tutorial-5-min.md), bring your own compiled graph.
The [official LangGraph adaptation](examples/official_langgraph_basic/) shows
minimal registration wiring; the [upstream compatibility matrix](docs/upstream-compatibility.md)
records representative Graph API, Functional API, interrupt, streaming, memory
and parallel cases, including unverified or substituted behavior.

Choose an Azure-specific recipe only when you need it:

- [Azure OpenAI](examples/azure_openai_agent/) for model-provider wiring.
- [Conversation memory](examples/conversation_memory/) for a local stateful graph,
  or [tool calling](examples/tool_calling_agent/) for tool/OpenAPI wiring.
- [Persistent production wiring](examples/production_persistent_agent/) and the
  [Flex Consumption + Blob reference](docs/production-reference.md) for deployment
  tradeoffs, identity and shared state. Historical live runs are scoped evidence,
  not universal scale-out or release certification.

These are independent recipes, not prerequisites or a progression through every
custom app. The [optional capability guide](docs/configuration.md#choose-an-optional-capability)
explains when streaming, persistence or Durable are needed.

## Documentation

Read in this order (the [documentation site](https://yeongseon.dev/azure-functions-python/langgraph/) follows it):

1. [Installation](docs/installation.md) and [Quickstart](docs/getting-started.md)
2. [5-minute tutorial](docs/tutorial-5-min.md), then [deployment](docs/deployment.md)
3. [Production guide](docs/production-guide.md) and [security](SECURITY.md)
4. Reference: [configuration](docs/configuration.md), [usage](docs/usage.md),
   [upstream LangGraph compatibility matrix](docs/upstream-compatibility.md),
   [adapter reference, optional features and migrations](docs/adapter-reference.md),
   [architecture](docs/architecture.md), [finite SDK support matrix](COMPATIBILITY.md)
   (partial compatibility, not Platform parity)
5. [Examples](examples/README.md) and [troubleshooting](docs/troubleshooting.md)

Maintainers and contributors: [Contributing](CONTRIBUTING.md), [product scope](PRD.md),
[design](DESIGN.md), [release process](docs/release_process.md).
AI tooling: [llms.txt](llms.txt), [llms-full.txt](llms-full.txt), [AGENTS.md](AGENTS.md).

## Contributing

Contributions are welcome. The [Contributing Guide](CONTRIBUTING.md) covers local setup, the checks to run, and the pull request workflow.

Looking for something to work on?

- [Good first issue](https://github.com/yeongseon/azure-functions-langgraph-python/labels/good%20first%20issue): small, self-contained starter tasks.
- [Help wanted](https://github.com/yeongseon/azure-functions-langgraph-python/labels/help%20wanted): tasks that may need more familiarity with this codebase or Azure Functions.

Before starting, follow [Issue or direct PR?](CONTRIBUTING.md#issue-or-direct-pr)
and [Contributor-reserved issues](CONTRIBUTING.md#contributor-reserved-issues)
for the lightest contribution path and how to check existing claims. Either list
can be empty at any time; bug reports and small documentation corrections are welcome.

Part of the Azure Functions Python DX Toolkit. Integrated application recipes
live in the [cookbook](https://github.com/yeongseon/azure-functions-cookbook-python);
this package owns serving compiled graphs, not prompts, models or tool frameworks.

Independent community project; not affiliated with Microsoft or LangChain.
Azure, Azure Functions and LangGraph are their owners' trademarks. [MIT](LICENSE).
