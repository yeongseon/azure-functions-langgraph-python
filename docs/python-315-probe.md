# Python 3.15 candidate installation evidence

Python 3.15 is **not supported** by this package. This record addresses the
installation investigation in [issue #1014](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1014),
not an Azure Functions deployment or a new compatibility promise.

## November 28 pre-release probe

### Scope and interpreter

On 2026-11-28, the source at commit
`8f63a6c5277dcc6fb73836daabee7ec26c8c74b8` was probed on Linux x86_64,
glibc 2.35. `uv 0.11.7` obtained **CPython 3.15.0a8**, not a final release,
using `uv python install 3.15`. Its installation directory, cache and seeded
virtual environment were owned by the issue worktree. The existing shared
`python3.15` executable was not replaced or used. pip in the candidate venv
was 26.3. No real Azure operation was performed.

The earlier maintainer comment on the issue reports a different interpreter,
3.15.0 final, and diagnostic environments missing `orjson`. Those results
are historical, attributed evidence; they were not reproduced or counted as
passing runtime tests in this pre-release run.

### Observed boundaries

All dry runs below used the candidate venv's `python -m pip install`.
Successful dependency resolution means only **would install**, not installed,
imported, exercised or supported. Dependency ranges were copied from current
metadata; optional dependency probes did not bypass the adapter's own bound.

| Selection | Result | Boundary observed |
| --- | --- | --- |
| Source tree, `--dry-run --no-deps .` | Failed during metadata generation | The isolated build environment's `packaging` calls `builtins.sentinel`, absent in 3.15.0a8; Hatchling cannot finish metadata generation |
| Candidate wheel built by `make build` on Python 3.11, `--dry-run --no-deps` | Rejected | `requires a different Python: 3.15.0 not in '<3.15,>=3.11'`; pip's diagnostic omits the alpha suffix, but the interpreter was 3.15.0a8 |
| `langgraph>=1,<2` (resolved candidate 1.2.24) | Failed | `zstandard==0.25.0` source-build requirements hit the same `packaging`/`builtins.sentinel` error |
| `azure-functions-openapi>=0.30,<1` | Rejected | Available 0.30.0, 0.30.1 and 0.31.0 releases declare `>=3.11,<3.15` |
| `langgraph-sdk>=0.2.2,<0.5` (candidate 0.4.14) | Failed | Transitive `zstandard` build-requirements error, as above |
| `azure-storage-blob>=12,<13` | Dry run succeeded | Candidate 12.31.1; storage calls not run |
| `azure-data-tables>=12,<13` | Dry run succeeded | Candidate 12.7.0; storage calls not run |
| `azure-identity>=1.16,<2` | Dry run succeeded | Candidate 1.27.0; credentials not requested |
| `langgraph-checkpoint-postgres>=3,<4` | Failed | Candidate 3.2.1; transitive `zstandard` build-requirements error |
| `langgraph-checkpoint-sqlite>=3,<4` | Failed | Candidate 3.1.3; transitive `zstandard` build-requirements error |
| `langgraph-checkpoint-cosmosdb>=0.2,<0.5` | Failed | Candidate 0.4.0; transitive `zstandard` build-requirements error |
| `opentelemetry-api>=1.20,<2` | Dry run succeeded | Candidate 1.45.2; observer not exercised |
| `psycopg[binary]>=3,<4`, streaming and Durable dependencies together | Dry run succeeded | Candidates 3.3.9, `azurefunctions-extensions-http-fastapi` 1.0.1 and `azure-functions-durable` 1.7.0; no database, transport or orchestration runtime tested |
| Official basic example's unchanged `requirements.txt` | Rejected | Published `azure-functions-langgraph==0.14.2` excludes 3.15; upstream graph and HTTP handler were not run |
| Actual installation of `orjson==3.13.0` | Failed building wheel | pip selected the source distribution; installed Rust 1.94.0 cannot build a package requiring Rust 1.95 |
| Pydantic floor `==2.7.4`, `--dry-run --only-binary=:all:` | Rejected | No compatible wheel for its exact `pydantic-core==2.18.4`; this does not prove a source build is impossible |

Native invoke/stream/state, real OpenAPI interoperability, actual SDK calls,
adapter persistence and the official graph therefore remain **unverified on
3.15**. There was no dependency-complete adapter installation. No missing
dependency was stubbed out and no `Requires-Python` check was overridden.

### Reproduce the installation probes

Run in an owned checkout. Keep the absolute path printed by uv, not a shared
executable discovered through PATH. If uv cannot obtain 3.15, record that
failure instead of substituting another interpreter. A later download or
resolver may produce different versions and requires a new dated record.

```bash
export UV_PYTHON_INSTALL_DIR="$PWD/.candidate-python"
export UV_CACHE_DIR="$PWD/.uv-cache"
uv python install 3.15.0a8
# Path obtained in this run; substitute only the actual downloaded interpreter.
uv venv --seed --python \
  "$UV_PYTHON_INSTALL_DIR/cpython-3.15.0a8-linux-x86_64-gnu/bin/python3.15" .venv-315
.venv-315/bin/python --version
.venv-315/bin/python -m pip install --dry-run --no-deps .
.venv-315/bin/python -m pip install --dry-run 'langgraph>=1,<2'
.venv-315/bin/python -m pip install --dry-run 'azure-functions-openapi>=0.30,<1'
.venv-315/bin/python -m pip install --dry-run 'langgraph-sdk>=0.2.2,<0.5'
.venv-315/bin/python -m pip install --dry-run -r examples/official_langgraph_basic/requirements.txt
.venv-315/bin/python -m pip install 'orjson==3.13.0'
.venv-315/bin/python -m pip install --dry-run --only-binary=:all: 'pydantic==2.7.4'
```

The storage and other optional dependency probes use the same dry-run command
with each table entry's requirement. Build the candidate wheel using
`make build` in a separate owned Python 3.11 Hatch environment, then pass its
actual wheel path to the candidate command with `--dry-run --no-deps`.

## December 3 final-interpreter probe

On 2026-12-03, commit `5443fcdc16f1cf725fd0019e459d87cff27246d6` was
probed from an isolated worktree on Linux x86_64, glibc 2.35. `uv 0.11.7`
listed an existing **CPython 3.15.0 final** and `uv venv --seed --python 3.15`
selected it (Clang 22.1.3, GIL enabled). The interpreter was not installed or
modified by this run. All candidate virtual environments and uv cache were
under `/tmp/opencode/py315`; pip was 26.3. `make build` succeeded using an owned
Hatch environment on Python 3.11.15 and produced
`azure_functions_langgraph-0.15.0-py3-none-any.whl` plus its sdist. No version
or dependency metadata was edited, and no cloud calls were made.

These are actual installation attempts, not dry runs. Independent dependency
successes do not mean the adapter or an adapter extra installed successfully.

| Selection | Observed outcome |
| --- | --- |
| Candidate wheel, base, `[openapi]`, and `[azure-blob,azure-table,azure-identity,postgres,sqlite,cosmos,otel]`, each in a fresh venv | All three pip installs rejected the adapter's `>=3.11,<3.15` requirement |
| `langgraph>=1,<2`, `langgraph-sdk>=0.2.2,<0.5`, and `langchain` together; also SDK alone | Failed building transitive `orjson==3.13.0`: installed Rust 1.94.0 is below its required 1.95 |
| Each of `langgraph-checkpoint-postgres>=3,<4`, `langgraph-checkpoint-sqlite>=3,<4`, `langgraph-checkpoint-cosmosdb>=0.2,<0.5` | Same `orjson` source-build failure; no persistence runtime exercised |
| `orjson` binary-only; separately `orjson==3.13.0` with source builds allowed | No compatible binary distribution on this image; source build failed for the Rust version above. This is an image/toolchain blocker, not proof all 3.15 environments fail |
| `zstandard` | Built and installed 0.25.0; the alpha run's build-requirements `sentinel` failure was not reproduced |
| `azure-functions-openapi>=0.30,<1` | Rejected available companion releases' own `<3.15` requirement; bridge interoperability unverified |
| `pydantic==2.7.4 --only-binary=:all:` | No compatible `pydantic-core==2.18.4` wheel; source-build feasibility not tested |
| `pydantic>=2.7.4,<3` | Installed and imported 2.14.4 with core 2.50.5; this does not certify the declared floor |
| Independent Blob, Table, Identity, PostgreSQL driver and OTel dependencies | Installed Blob 12.31.1, Table 12.7.0, Identity 1.27.1, psycopg/psycopg-binary 3.3.9, OTel API 1.45.3 and cryptography 50.0.2; `pip check` passed. Blob/Table/Identity/psycopg/cryptography imports passed; no clients, credentials or connections used |
| Native graph `tests/test_integration.py` and official basic example tests | Two collection errors (`No module named 'azure'`) after failed dependency installation; zero runtime tests passed |
| Official basic example's unchanged requirements; direct `upstream_graph.py` execution | Requirements rejected published adapter 0.14.2's Python bound; direct execution failed importing missing `langchain` |
| Package import in the pip-rejected environment | `ModuleNotFoundError: azure_functions_langgraph`, as expected after rejection, not an adapter runtime defect |

One separate diagnostic used `uv pip install --no-deps` on the unchanged wheel.
uv accepted it despite its Python bound; `pip check` reported all four direct
dependencies missing. In that environment, `import azure_functions_langgraph`
succeeded and reported version `0.15.0`. Importing runtime objects via
`from azure_functions_langgraph import LangGraphApp` raised `ImportError` caused
by missing `azure`. This is not a dependency-complete or supported
installation. No dependencies were stubbed and no successful native graph,
SDK client, OpenAPI bridge or official-example runtime result is claimed.

### Commands and retained local evidence

Commands ran from an isolated worktree, with follow-up validation of the
retained environment confirmed from the workspace. The wheel path below is the
artifact actually built. Failure logs and version inventories remain local under
`/tmp/opencode/py315`, not release certification artifacts.

```bash
export UV_CACHE_DIR=/tmp/opencode/py315/cache
export HATCH_DATA_DIR=/tmp/opencode/py315/hatch-data
export HATCH_CACHE_DIR=/tmp/opencode/py315/hatch-cache
uv python list
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
uv venv --seed --python 3.15 /tmp/opencode/py315/base
/tmp/opencode/py315/base/bin/python -VV
/tmp/opencode/py315/base/bin/python -m pip --version
# The other three venvs were also created with --python 3.15 in this run.
# For reproduction, pin the same verified interpreter through the base venv:
uv venv --seed --python /tmp/opencode/py315/base/bin/python /tmp/opencode/py315/base-probe
uv venv --seed --python /tmp/opencode/py315/base/bin/python /tmp/opencode/py315/openapi-probe
uv venv --seed --python /tmp/opencode/py315/base/bin/python /tmp/opencode/py315/storage-probe
/tmp/opencode/py315/base-probe/bin/python -m pip install "$WHEEL"
/tmp/opencode/py315/openapi-probe/bin/python -m pip install "$WHEEL[openapi]"
/tmp/opencode/py315/storage-probe/bin/python -m pip install "$WHEEL[azure-blob,azure-table,azure-identity,postgres,sqlite,cosmos,otel]"
/tmp/opencode/py315/base/bin/python -m pip install 'langgraph>=1,<2' 'langgraph-sdk>=0.2.2,<0.5' langchain
/tmp/opencode/py315/base/bin/python -m pip install 'langgraph-sdk>=0.2.2,<0.5'
/tmp/opencode/py315/base/bin/python -m pip install 'azure-functions-openapi>=0.30,<1'
/tmp/opencode/py315/base/bin/python -m pip install --only-binary=:all: 'pydantic==2.7.4'
/tmp/opencode/py315/base/bin/python -m pip install --only-binary=:all: orjson
/tmp/opencode/py315/base/bin/python -m pip install orjson==3.13.0
/tmp/opencode/py315/base/bin/python -m pip install zstandard
/tmp/opencode/py315/base/bin/python -m pip install pytest pytest-asyncio pytest-cov
/tmp/opencode/py315/base/bin/python -m pytest -c tools/wheel-tests.ini --import-mode=importlib -p no:cacheprovider tests/test_integration.py tests/test_official_langgraph_basic_example.py --no-cov -q
/tmp/opencode/py315/base/bin/python -m pip install -r examples/official_langgraph_basic/requirements.txt
/tmp/opencode/py315/base/bin/python examples/official_langgraph_basic/upstream_graph.py
/tmp/opencode/py315/base/bin/python -m pip install 'pydantic>=2.7.4,<3'
```

The checkpoint dependency commands installed each table entry separately with
`python -m pip install`; the independent storage command installed
`'azure-storage-blob>=12,<13' 'azure-data-tables>=12,<13' 'azure-identity>=1.16,<2'
'psycopg[binary]>=3,<4' 'opentelemetry-api>=1.20,<2'` in `storage-probe`.
`uv pip install --python /tmp/opencode/py315/base-probe/bin/python --no-deps
dist/azure_functions_langgraph-0.15.0-py3-none-any.whl` was the diagnostic-only
installation, followed by that venv's `python -m pip check`,
`python -c 'import azure_functions_langgraph as pkg; print(pkg.__version__)'`, and
`python -c 'from azure_functions_langgraph import LangGraphApp'`.

## December 21 released-interpreter qualification probe

On 2026-12-21, `main` at
`a45c3c295f8ca3413dc2425ada2843f12fce3a22` was probed on Linux x86_64,
glibc 2.39. `uv 0.14.0` downloaded **CPython 3.15.3** (Clang 23.1.3, GIL
enabled) into an isolated directory; each selection below used a fresh
seeded virtual environment with pip 26.3.1. A candidate copy of the source
differed from `main` in exactly one line, `requires-python = ">=3.11,<3.16"`,
so ordinary pip installs could be attempted with every other metadata and
dependency check enforced: no `--ignore-requires-python`, no stubbed
dependency, and no dependency-floor change. The candidate wheel was built
with `make build` (Hatch 1.18.2) from that copy and reports version 0.17.1.
No Azure operation was performed.

| Selection | Observed outcome |
| --- | --- |
| Unchanged `main` source | Rejected as declared: `requires a different Python: 3.15.3 not in '<3.15,>=3.11'` |
| Candidate source, base install | Installed; `pip check` passed. Resolved `langgraph` 1.3.5, `langgraph-sdk` 0.4.17, `langchain-core` 1.9.6, `azure-functions` 2.4.0, `pydantic` 2.14.4 and `zstandard` 0.26.0 (cp315 wheel) |
| Candidate wheel, base install | Installed; `pip check` passed, same resolved versions as the source install |
| Candidate wheel with the `azure-blob`, `azure-table`, `azure-identity`, `postgres`, `sqlite`, `cosmos`, `otel`, `streaming` and `durable` extras | Installed; `pip check` passed. Resolved `azure-storage-blob` 12.31.1, `azure-data-tables` 12.7.0, `azure-identity` 1.27.1, `langgraph-checkpoint-postgres` 3.3.0, `langgraph-checkpoint-sqlite` 3.2.0, `langgraph-checkpoint-cosmosdb` 0.4.0, `psycopg`/`psycopg-binary` 3.3.10, `opentelemetry-api` 1.45.3, `azurefunctions-extensions-http-fastapi` 1.0.1 and `azure-functions-durable` 1.7.0 |
| Candidate wheel with the `openapi` extra | **Failed.** Every published `azure-functions-openapi` release in the declared range, including 0.32.2, declares `Requires-Python >=3.11,<3.15`; pip found no matching distribution. The OpenAPI bridge therefore remains unverified on 3.15 |
| `orjson` binary-only | Installed 3.13.0 from its cp315 `manylinux_2_39` wheel, which this glibc 2.39 image accepts; the December 3 glibc 2.35 blocker does not apply here. `orjson` is no longer a resolved dependency of the base install |
| `zstandard` | Installed 0.26.0 from a cp315 wheel as part of the base resolution; no source build was needed |
| `pydantic==2.7.4 --only-binary=:all:` | **Failed.** No compatible wheel exists for its exact `pydantic-core==2.18.4` pin, so the declared Pydantic floor still cannot be installed on 3.15; the resolved 2.14.4 above does not certify the floor |

Functional evidence came from the installed candidate wheel (imports resolved
from site-packages, verified by module path), with `pytest` 9.2.0,
`pytest-asyncio` and `langchain` 1.7.1 added for the test run only:

```bash
python -m pytest -c tools/wheel-tests.ini --import-mode=importlib \
  -p no:cacheprovider tests/test_integration.py tests/test_sdk_contracts.py \
  tests/test_streaming_app.py tests/test_official_langgraph_basic_example.py \
  tests/test_checkpointers_azure_blob.py tests/test_stores_azure_table.py
# 327 passed, 1 skipped
```

The single skip is the Blob conformance case that requires the
`langgraph-checkpoint-conformance` package, which was not installed in the
probe environment. Native graph integration, SDK contracts, streaming, the
official basic example, and the offline Blob checkpointer and Table store
suites passed on 3.15.3. This is handler-level and offline evidence only: no
Azure Functions host, deployment, or live storage call was exercised, and
Azure Functions lists Python 3.15 as Preview rather than generally available.

Two blockers keep this from being a complete supported selection: the
`openapi` extra cannot be installed at all, and the declared Pydantic floor
has no installable wheel. Expanding the range anyway would require either
silently omitting the OpenAPI companion on 3.15 or raising the Pydantic floor
merely to pass the probe; both are out of scope for this issue. The declared
exclusion is therefore retained, with the base and non-OpenAPI extras now
known to install and pass representative contracts on a released 3.15
interpreter.

## Metadata and CI disposition

Retain `Requires-Python = ">=3.11,<3.15"`, the Python 3.11–3.14 classifiers,
the Azure Functions interpreter-marker split and all dependency bounds.
These results do not justify a new classifier, a relaxed upper bound, a
higher Pydantic floor or a workaround that silently omits the OpenAPI extra.
The existing CI remains unchanged: the 3.11–3.14 suite matrix, the 95% coverage
gate on 3.11, the exact-floor lane (including `langsmith<0.15`), LangGraph
minimum/latest lanes and SDK legacy/maximum lanes preserve existing coverage.
Configured CI axes are not evidence that this local run exercised those axes.

The December 21 evidence establishes that the base package and every extra
except `openapi` install normally and pass representative contracts on
CPython 3.15.3, but it still does not establish a complete supported 3.15
selection: the OpenAPI companion and the Pydantic floor remain blocked
upstream, and no Azure host evidence exists.
The maintainer approved an experimental, free-runner-only diagnostic lane
(`.github/workflows/python-315-probe.yml`). It runs weekly and on manual
dispatch on a GitHub-hosted `ubuntu-24.04` runner (glibc 2.39, which accepts the
`orjson` wheel that the December 3 image could not use), is not part of the
required checks, and uses no secrets. It first confirms that a normal
installation is still rejected by `Requires-Python`, then installs with
`--ignore-requires-python` and runs the unit suite for diagnosis only. Its
results are not support evidence and do not change the declared range.
Existing informational 3.14 Azure SDK compatibility coverage is retained,
not repurposed as 3.15 evidence. Before expanding support, the remaining
upstream blockers must clear: an `azure-functions-openapi` release that
accepts 3.15 (then real OpenAPI bridge checks on the candidate), and a
Pydantic floor that installs on 3.15 or a separately justified floor change.
Then extend `Requires-Python`, classifiers, docs and CI coverage together,
starting with a targeted 3.15 lane, and keep Azure hosting support separate
until official host and deployment evidence exists.

Package installation and Azure host support are separate. Existing deployment
evidence stays scoped to the named runs in
[Compatibility Policy](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/COMPATIBILITY.md)
and the [official example](https://github.com/yeongseon/azure-functions-langgraph-python/tree/main/examples/official_langgraph_basic).
Nothing here adds a 3.15 deployment claim. This records the investigation and
the decision to retain the current support boundary; future support expansion
still requires the runtime evidence above. Issue checkboxes were not changed.
