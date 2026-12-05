"""The Postgres example rejects a missing or empty connection setting before it connects (#926)."""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
import pytest

import azure_functions_langgraph
from azure_functions_langgraph.checkpointers import postgres as postgres_module
from tests.example_imports import load_example_file

OperationalError = pytest.importorskip("psycopg").OperationalError
conninfo_to_dict = pytest.importorskip("psycopg.conninfo").conninfo_to_dict

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "production_persistent_agent" / "function_app.py"
SETTING = "LANGGRAPH_POSTGRES_CONNECTION_STRING"
SETUP_SETTING = "LANGGRAPH_POSTGRES_SETUP"
FAKE_DSN = "postgresql://fake-user:fake-secret@db.invalid:5432/fake"
EXPECTED_MESSAGE = (
    "LANGGRAPH_POSTGRES_CONNECTION_STRING is not set or is empty. "
    "Set it in local.settings.json (local) or Function App settings (Azure)."
)


class Recorder:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.calls: list[tuple[str, bool]] = []


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    rec = Recorder()
    real_app = azure_functions_langgraph.LangGraphApp

    def spy_factory(conn_string: str, *, setup: bool = True) -> InMemorySaver:
        rec.events.append("factory")
        rec.calls.append((conn_string, setup))
        return InMemorySaver()

    def spy_app(*args: Any, **kwargs: Any) -> Any:
        rec.events.append("app")
        return real_app(*args, **kwargs)

    monkeypatch.setattr(postgres_module, "create_postgres_checkpointer", spy_factory)
    monkeypatch.setattr(azure_functions_langgraph, "LangGraphApp", spy_app)
    monkeypatch.delenv(SETTING, raising=False)
    monkeypatch.delenv(SETUP_SETTING, raising=False)
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", "postgres")
    monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "inprocess")
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    return rec


def _load() -> ModuleType:
    return load_example_file(EXAMPLE, "postgres_example_function_app")


@pytest.mark.parametrize("value", [None, "", "   \t"])
def test_missing_empty_or_blank_setting_is_rejected_when_loaded(
    value: str | None, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: the setting is missing, empty or whitespace-only
    if value is not None:
        monkeypatch.setenv(SETTING, value)

    # When: the example is imported
    with pytest.raises(RuntimeError) as info:
        _load()

    # Then: the fixed message is raised, no value is echoed and the factory never ran
    assert str(info.value) == EXPECTED_MESSAGE
    assert recorder.calls == []
    assert recorder.events == []


@pytest.mark.parametrize(
    ("setup_env", "expected_setup"), [(None, True), ("false", False), ("true", True)]
)
def test_valid_setting_reaches_factory_with_bounded_startup_before_app_is_built(
    setup_env: str | None,
    expected_setup: bool,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: a valid-looking setting with surrounding whitespace, and an optional setup flag
    padded = f"  {FAKE_DSN}  "
    monkeypatch.setenv(SETTING, padded)
    if setup_env is not None:
        monkeypatch.setenv(SETUP_SETTING, setup_env)

    # When: the example is imported
    module = _load()

    # Then: credentials are preserved, while connection and setup waits are bounded.
    connection, setup = recorder.calls[0]
    assert conninfo_to_dict(connection) == {
        **conninfo_to_dict(FAKE_DSN),
        "connect_timeout": "3",
    }
    assert setup == expected_setup
    assert recorder.events == ["factory", "app"]
    assert hasattr(module, "app")


def test_postgres_connection_failure_names_dependency_without_secret(
    recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: libpq fails with a credential-bearing diagnostic.
    monkeypatch.setenv(SETTING, FAKE_DSN)

    def fail(conn_string: str, *, setup: bool = True) -> InMemorySaver:
        raise OperationalError("fake-secret")

    monkeypatch.setattr(postgres_module, "create_postgres_checkpointer", fail)
    # When: startup attempts the connection.
    with pytest.raises(RuntimeError) as info:
        _load()
    # Then: the example names the dependency but suppresses credential text.
    assert "Postgres startup failed" in str(info.value)
    assert SETTING in str(info.value)
    assert "fake-secret" not in str(info.value)
    assert info.value.__suppress_context__
