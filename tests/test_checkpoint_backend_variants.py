"""Settings variants of the production reference: SQLite restart persistence and bad selector."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType

import azure.functions as func
import pytest

from tests.example_imports import load_example_file

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "production_persistent_agent"
THREAD_ID = "variant-thread"


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_BLOB_ACCOUNT_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    monkeypatch.delenv("LANGGRAPH_ENABLE_PLATFORM", raising=False)
    monkeypatch.delenv("LANGGRAPH_ENABLE_DISTRIBUTED_LOCK", raising=False)
    # Explicit single-instance declaration, required by every non-Blob backend.
    monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "inprocess")


def _load() -> ModuleType:
    return load_example_file(EXAMPLE / "function_app.py", "_backend_variant_example")


def _invoke(module: ModuleType, text: str) -> dict[str, object]:
    handler = next(
        fn.get_user_function()
        for fn in module.app.get_functions()
        if fn.get_function_name() == "aflg_production_persistent_agent_invoke"
    )
    body = json.dumps(
        {
            "input": {"messages": [{"role": "human", "content": text}]},
            "config": {"configurable": {"thread_id": THREAD_ID}},
        }
    ).encode()
    request = func.HttpRequest(
        method="POST",
        url="/api/graphs/production_persistent_agent/invoke",
        body=body,
        headers={"Content-Type": "application/json"},
        route_params={"name": "production_persistent_agent"},
    )
    return json.loads(handler(request).get_body())  # type: ignore[no-any-return]


def _last_reply(result: dict[str, object]) -> str:
    output = result["output"]
    assert isinstance(output, dict)
    return str(output["messages"][-1]["data"]["content"])


@pytest.fixture
def sqlite_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    # ImportError (not only ModuleNotFoundError): at the minimum langgraph floor the installed
    # sqlite package can be present yet fail to import against the older langgraph.
    try:
        importlib.import_module("langgraph.checkpoint.sqlite")
    except ImportError as exc:
        pytest.skip(f"SQLite extra is unavailable or incompatible: {exc}")
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", "sqlite")


def test_sqlite_state_survives_closing_and_rebuilding_app(
    sqlite_backend: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: one SQLite file shared by two freshly built apps
    monkeypatch.setenv("LANGGRAPH_SQLITE_PATH", str(tmp_path / "db.sqlite"))
    first_app = _load()
    first = _last_reply(_invoke(first_app, "first"))
    first_app.checkpointer.conn.close()

    # When: the app is rebuilt from nothing and the same thread is invoked again
    second_app = _load()
    second = _last_reply(_invoke(second_app, "second"))
    second_app.checkpointer.conn.close()

    # Then: only the file carried the first turn forward
    assert first == "[fake model] observed 1 human turn(s)"
    assert second == "[fake model] observed 2 human turn(s)"


def test_separate_sqlite_files_do_not_share_state(
    sqlite_backend: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: two runs on different files (the control that lets the test above fail)
    replies = []
    for name in ("a.sqlite", "b.sqlite"):
        monkeypatch.setenv("LANGGRAPH_SQLITE_PATH", str(tmp_path / name))
        module = _load()
        replies.append(_last_reply(_invoke(module, "hello")))
        module.checkpointer.conn.close()

    # Then: nothing carries over
    assert replies == ["[fake model] observed 1 human turn(s)"] * 2


def test_unsupported_backend_is_rejected_without_echoing_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: a selector value that is not a supported variant
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", "redis-canary")

    # When / Then: startup names the setting and the choices, never the supplied value
    with pytest.raises(RuntimeError, match="LANGGRAPH_CHECKPOINT_BACKEND.*blob, sqlite") as info:
        _load()
    assert "canary" not in str(info.value)


@pytest.mark.parametrize("backend", ["sqlite", "postgres", "cosmos"])
@pytest.mark.parametrize("declared", [False, True])
def test_non_blob_backend_fails_closed_without_single_instance_declaration(
    backend: str, declared: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: a non-Blob backend with its settings and offline factories
    if backend == "postgres":
        pytest.importorskip("psycopg")
    from langgraph.checkpoint.memory import InMemorySaver

    from azure_functions_langgraph.checkpointers import cosmos, postgres, sqlite

    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", backend)
    monkeypatch.setenv("LANGGRAPH_POSTGRES_CONNECTION_STRING", "postgresql://u:p@db.invalid/x")
    monkeypatch.setenv("AZURE_COSMOS_ENDPOINT", "https://cosmos.invalid")
    monkeypatch.setenv("COSMOS_KEY", "key")
    monkeypatch.setenv("LANGGRAPH_SQLITE_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setattr(postgres, "create_postgres_checkpointer", lambda *a, **k: InMemorySaver())
    monkeypatch.setattr(cosmos, "create_cosmos_checkpointer", lambda **k: InMemorySaver())
    if backend == "sqlite":
        monkeypatch.setattr(sqlite, "create_sqlite_checkpointer", lambda *a, **k: InMemorySaver())
    if not declared:
        monkeypatch.delenv("AZFUNC_LANGGRAPH_LOCK_BACKEND")

    # When / Then: the silent in-process-lock downgrade is refused unless declared
    if declared:
        assert _load().app.get_functions()
        return
    with pytest.raises(RuntimeError, match="AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess"):
        _load()


def test_runtime_route_omits_absent_blob_and_identity_distributions(
    sqlite_backend: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: a SQLite app in an environment without the Azure Storage/Identity SDKs
    import importlib.metadata as metadata

    real = metadata.version

    def fake(name: str) -> str:
        if name in {"azure-storage-blob", "azure-identity"}:
            raise metadata.PackageNotFoundError(name)
        return real(name)

    monkeypatch.setenv("LANGGRAPH_SQLITE_PATH", str(tmp_path / "db.sqlite"))
    module = _load()
    monkeypatch.setattr(module, "version", fake)

    # When: the runtime route is called
    handler = module.reference_runtime.build().get_user_function()
    payload = json.loads(
        handler(func.HttpRequest(method="GET", url="/api/reference/runtime", body=b"")).get_body()
    )
    module.checkpointer.conn.close()

    # Then: only relevant distributions are reported and the route does not raise
    assert "blob" not in payload and "identity" not in payload
    assert payload["langgraph"] == real("langgraph")
