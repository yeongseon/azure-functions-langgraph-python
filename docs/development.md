# Development

## Setup

Clone the repository and enter its directory:

```bash
git clone https://github.com/yeongseon/azure-functions-langgraph-python.git
cd azure-functions-langgraph-python
```

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python on
`PATH`, then run:

```bash
make install
```

The setup command uses the repository-local Hatch if available; an existing
PATH-installed Hatch is also supported, or set `HATCH` explicitly. On a fresh
checkout without Hatch it creates `.venv` and installs Hatch with uv. It uses the
installed Python (set `PYTHON=python3.11` if needed) and does not download an
interpreter. A completed bootstrap does not call uv again.

Running `make install` will:

1. Bootstrap Hatch only when needed
2. Create the default Hatch virtual environment using its uv installer with all development dependencies
3. Install pre-commit hooks (outside CI)

Hatch still manages environments, commands and package builds (Hatchling stays
the build backend). `installer = "uv"` on the default environment is inherited by
the `cosmos`, `table` and `openapi` environments and by every workflow that runs
`hatch env create` or `hatch run` (security, docs, maintenance and the release
`lib-tests` gate). Those environments use the uv that Hatch itself depends on, so
its version floats with Hatch. The quality and test jobs in `ci-test.yml` install
with uv 0.13.9 pinned through `astral-sh/setup-uv` with checksum verification; the
pip-based consumer, compatibility and Azure deployment paths remain unchanged.
uv is required when bootstrapping the local Hatch and for the PowerShell steps below;
a Hatch you installed yourself already brings uv.

See [CONTRIBUTING.md: Project Commands](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/CONTRIBUTING.md#project-commands) for detailed instructions and additional targets.

### Windows

The `Makefile` is written for a POSIX shell (`command -v`, `mktemp`, `trap`, and
`.venv/bin/` paths). It does not run in Windows PowerShell or `cmd.exe`, and `make`
is not installed on Windows by default. Pick one of these:

- **WSL 2 (recommended).** Install a Linux distribution with `wsl --install`, clone
  the repository inside the Linux filesystem (not under `/mnt/c`, which is slow),
  and follow the steps above unchanged. CI also runs on Linux, so results match.
- **Native PowerShell.** Install
  [uv](https://docs.astral.sh/uv/getting-started/installation/) on your `PATH`,
  then install Hatch yourself and run the scripts the `Makefile` wraps. They are defined under `[tool.hatch.envs.default.scripts]` in
  `pyproject.toml`:

```powershell
uv venv --no-python-downloads --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe hatch
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # only if activation is blocked
.venv\Scripts\Activate.ps1
hatch env create
hatch run lint
hatch run typecheck
hatch run test
```

  Use the same script names as the `make` targets (`format`, `lint`, `typecheck`,
  `test`, `security`). Targets that call `mktemp`, `trap` or Docker Compose
  directly (for example `make test-cosmos`) need WSL 2. The native PowerShell
  sequence above was run on one Windows 11 ARM64 machine with an x64 Python 3.11
  (`hatch env create` and `hatch run` for the default, `cosmos`, `table` and `openapi`
  environments; `hatch run test` ran the first third of the suite, then reached
  POSIX-only host-smoke lifecycle tests that terminate pytest on Windows). Native
  x64 Windows was not run.

**Windows on ARM64.** `pip install -e ".[dev]"` currently fails on Windows ARM64
with CPython 3.14: `langgraph-checkpoint-sqlite` requires `sqlite-vec`, which has no
Windows ARM64 distribution, so pip reports `ResolutionImpossible`. Use WSL 2, or an
x64 Python (which runs under emulation). Installing only the runtime package
(`pip install -e .`) is not affected. This was observed on one machine and has not
been checked with an x64 interpreter.

## Project structure

```
azure-functions-langgraph/
├── src/azure_functions_langgraph/   # Source code
│   ├── __init__.py                  # Package init, version, lazy import
│   ├── app.py                       # LangGraphApp class
│   ├── contracts.py                 # Pydantic models
│   ├── protocols.py                 # Protocol interfaces
│   └── py.typed                     # PEP 561 typed marker
├── tests/                           # Test suite
│   ├── conftest.py                  # Shared fixtures (FakeCompiledGraph, etc.)
│   ├── test_app.py                  # Core app tests
│   ├── test_contracts.py            # Contract model tests
│   ├── test_protocols.py            # Protocol tests
│   └── test_public_api.py           # Public API surface tests
├── examples/                        # Example applications
│   └── simple_agent/
│       └── graph.py
├── docs/                            # Documentation (MkDocs)
├── pyproject.toml                   # Project metadata and tool config
├── Makefile                         # Development commands
└── .pre-commit-config.yaml          # Pre-commit hooks
```

For the full catalog of example applications, references, and lifecycle decisions, see the [Examples inventory](examples-inventory.md).

## Makefile commands

| Command | Description |
|---------|-------------|
| `make install` | Create environment and install dependencies |
| `make test` | Run pytest test suite |
| `make lint` | Run ruff check + format check |
| `make format` | Auto-format code with ruff |
| `make typecheck` | Run mypy type checker |
| `make security` | Run bandit security scan |
| `make build` | Build sdist and wheel |
| `make cov` | Run tests with HTML coverage report |
| `make docs` | Build MkDocs documentation |
| `make docs-serve` | Serve docs locally |
| `make check` | Run lint + typecheck |
| `make check-all` | Run lint + typecheck + test + security |
| `make clean` | Remove build artifacts |
| `make clean-all` | Remove all generated files including venv |

## Code style

- **Formatter**: ruff format (line length 100)
- **Linter**: ruff check (rules and the complexity threshold are set in `pyproject.toml`)
- **Type checker**: mypy (strict mode)
- **Target**: Python 3.11+

## Adding a new feature

1. Write tests first in `tests/`
2. Implement in `src/azure_functions_langgraph/`
3. Run `make check-all` to verify everything passes
4. Update documentation if the public API changed

## Pre-commit hooks

Pre-commit hooks run automatically on `git commit`:

- ruff format check
- ruff lint check
- trailing whitespace removal
- end-of-file fixer
- YAML/TOML syntax check
- mypy type check
- bandit security scan

To run manually:

```bash
make precommit
```
