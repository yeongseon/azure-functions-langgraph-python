---
description: Install azure-functions-langgraph, check Python and Azure Functions prerequisites, and choose optional dependency extras for your existing graph.
---

# Installation

## Requirements

- Python 3.11–3.14 (`>=3.11,<3.15`). Azure Functions has GA support for Python
  3.11, 3.12, 3.13, and 3.14; see
  [Azure Functions supported languages](https://learn.microsoft.com/en-us/azure/azure-functions/supported-languages)
  for the current support window.
- Azure Functions Core Tools (for local development)
- An Azure Functions project using the [Python v2 programming model](https://learn.microsoft.com/en-us/azure/azure-functions/functions-reference-python)

Python 3.15 is not supported. The [isolated 3.15 probes](python-315-probe.md)
record the November 28 pre-release and December 3 final-interpreter installation
and dependency blockers without expanding package metadata or Azure hosting claims.
The declared package range and classifiers cover 3.11–3.14; the configured unit
suite matrix covers those same minors, with the 95% coverage gate and exact
dependency-floor lane on 3.11. This is not a claim that every optional dependency
floor was tested on every interpreter. Local Functions host smoke jobs cover
3.11/3.12, and the separate local host-lanes workflow uses 3.11. Neither local
tests nor successful installation establish Azure plan/runtime support; deployment
evidence remains separately scoped in the
[compatibility policy](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/COMPATIBILITY.md).

## Install from PyPI

```bash
pip install azure-functions-langgraph
```

This installs the package along with its dependencies:

- `azure-functions` — Azure Functions Python SDK
- `langgraph` (>= 1.0, < 2.0) — LangGraph graph runtime
- `pydantic` (>= 2.7.4, < 3.0) — request/response validation

The authoritative constraints live in the package metadata (`pyproject.toml` /
`pip show azure-functions-langgraph`); the list above is a summary.

## Add to your requirements

In your Azure Functions project, choose an adapter release range verified for
your application. The following is the intentionally retained published-onboarding
baseline, not a recommendation to use an older release for new projects.
For the latest available release, check [PyPI](https://pypi.org/project/azure-functions-langgraph/)
and verify the graph contracts you need against that installed artifact.

Add the chosen range to `requirements.txt`, for example:

```text
azure-functions
langgraph>=1.0,<2.0
azure-functions-langgraph>=0.17.0,<0.18
```

Pin to the minor range you tested against. A few tagged versions have no files on PyPI (see
[Release status](release-status.md)), so an exact `==` pin to one of them cannot be resolved from PyPI,
while the range above includes published candidates and is not blocked by those missing versions. The default-path example
(`examples/simple_agent`, used by the [5-minute tutorial](tutorial-5-min.md)) and the four
primary learning-path examples use the same `>=0.17.0,<0.18` form. CI certifies only the
primary examples against the published release (see
[Dependency target and clean-install certification](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/README.md#dependency-target-and-clean-install-certification));
other examples may still target an older minor line.

Or if using `pyproject.toml`:

```toml
dependencies = [
    "azure-functions",
    "langgraph>=1.0,<2.0",
    "azure-functions-langgraph>=0.17.0,<0.18",
]
```

## Development installation

To work on the library locally, follow [Development Setup](development.md#setup) for the step-by-step repository setup with Hatch or the local `.venv` bootstrap.

## Verify installation

```python
import azure_functions_langgraph

print(azure_functions_langgraph.__version__)
# X.Y.Z — e.g. 0.10.0
```

```python
from azure_functions_langgraph import LangGraphApp

app = LangGraphApp()
print(app)
# LangGraphApp(auth_level=<AuthLevel.FUNCTION: 'function'>, health_auth_level=<AuthLevel.ANONYMOUS: 'anonymous'>, ...)
```

Deployed graph routes require an Azure Functions key by default (`FUNCTION`); `/api/health` is
`ANONYMOUS` unless `health_auth_level` is set. For local development
behavior, understanding host-level enforcement without cloud keys, and per-graph overrides, see
[native endpoint auth levels](configuration.md#native-endpoint-auth-levels).
