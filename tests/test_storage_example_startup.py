"""Offline startup checks for standalone storage and broker example wiring."""

from __future__ import annotations

import logging
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

from langgraph.checkpoint.memory import InMemorySaver
import pytest

from azure_functions_langgraph import locks
from azure_functions_langgraph.checkpointers import azure_blob, cosmos
from tests.example_imports import load_example_file

ServiceRequestError = pytest.importorskip("azure.core.exceptions").ServiceRequestError
TableClient = pytest.importorskip("azure.data.tables").TableClient
ContainerClient = pytest.importorskip("azure.storage.blob").ContainerClient
ROOT = Path(__file__).resolve().parents[1] / "examples"
SETTINGS = (
    "AZURE_STORAGE_CONNECTION_STRING",
    "AZURE_STORAGE_BLOB_ACCOUNT_URL",
    "AZURE_TABLE_ENDPOINT",
    "AZURE_TABLE_CONNECTION_STRING",
    "AzureWebJobsStorage",
    "AZURE_COSMOS_ENDPOINT",
    "COSMOS_KEY",
    "LANGGRAPH_BLOB_CONTAINER",
    "REFERENCE_TENANT",
    "ServiceBusConnection",
    "ServiceBusConnection__fullyQualifiedNamespace",
)
CASES = (
    ("persistent_agent_blob_table/function_app.py", "AZURE_STORAGE_CONNECTION_STRING"),
    ("official_langgraph_conversation/graph.py", "AZURE_STORAGE_CONNECTION_STRING"),
    ("production_persistent_agent/function_app.py", "AZURE_STORAGE_CONNECTION_STRING"),
    ("managed_identity_storage/function_app.py", "AZURE_STORAGE_CONNECTION_STRING"),
    ("cosmos_checkpoint_azure/function_app.py", "AZURE_COSMOS_ENDPOINT"),
    ("cosmos_checkpoint_azure/function_app.py", "COSMOS_KEY"),
    ("service_bus_agent/function_app.py", "ServiceBusConnection"),
    ("service_bus_sessions/function_app.py", "ServiceBusConnection"),
    ("existing_function_app/reference_function_app.py", "AZURE_STORAGE_BLOB_ACCOUNT_URL"),
    ("existing_function_app/reference_function_app.py", "LANGGRAPH_BLOB_CONTAINER"),
    ("existing_function_app/reference_function_app.py", "REFERENCE_TENANT"),
    ("e2e_app/lock_graph.py", "AzureWebJobsStorage"),
    ("e2e_durable_app/function_app.py", "AzureWebJobsStorage"),
)


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    monkeypatch.delenv("LANGGRAPH_AUTO_CREATE_STORAGE", raising=False)
    monkeypatch.delenv("LANGGRAPH_ENABLE_PLATFORM", raising=False)


def load(relative: str) -> ModuleType:
    return load_example_file(ROOT / relative, "startup_example")


@pytest.mark.parametrize(("relative", "missing"), CASES)
@pytest.mark.parametrize("value", [None, "", " \t "])
def test_required_setting_error_when_missing_or_blank(
    relative: str, missing: str, value: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: all required settings except one, with SDK construction kept offline.
    for name in SETTINGS:
        monkeypatch.setenv(name, "configured")
    monkeypatch.setattr(ContainerClient, "from_connection_string", Mock())
    monkeypatch.setattr(ContainerClient, "__init__", lambda self, *args, **kwargs: None)
    if relative.startswith(("production_persistent", "managed_identity")):
        for name in (
            "AZURE_STORAGE_CONNECTION_STRING",
            "AZURE_STORAGE_BLOB_ACCOUNT_URL",
            "AZURE_TABLE_ENDPOINT",
        ):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(missing, raising=False)
    if value is not None:
        monkeypatch.setenv(missing, value)
    if relative.startswith("service_bus"):
        monkeypatch.delenv("ServiceBusConnection__fullyQualifiedNamespace")
    if missing == "COSMOS_KEY":
        monkeypatch.setenv("AZURE_COSMOS_ENDPOINT", "https://cosmos.invalid")
    # When: the copied entrypoint is imported.
    with pytest.raises(RuntimeError) as info:
        load(relative)
    # Then: the error names the setting and both supported configuration locations.
    assert missing in str(info.value)
    assert "local.settings.json" in str(info.value)
    assert "Function App settings" in str(info.value)


@pytest.mark.parametrize(
    "relative",
    [
        "persistent_agent_blob_table/function_app.py",
        "official_langgraph_conversation/graph.py",
        "production_persistent_agent/function_app.py",
        "managed_identity_storage/function_app.py",
    ],
)
def test_blob_startup_failure_has_bounded_calls_and_safe_message(
    relative: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: an existing Blob probe fails, as an unreachable SDK transport would.
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    monkeypatch.setenv("LANGGRAPH_AUTO_CREATE_STORAGE", "true")
    client = Mock()
    client.exists.side_effect = ServiceRequestError("credential-canary")
    client.create_container.side_effect = ServiceRequestError("credential-canary")
    factory = Mock(return_value=client)
    monkeypatch.setattr(ContainerClient, "from_connection_string", factory)
    monkeypatch.setattr(TableClient, "from_connection_string", Mock())
    # When: startup reaches the existing storage probe.
    with pytest.raises(RuntimeError) as info:
        load(relative)
    # Then: retries cannot extend the connection/read budgets and values are not echoed.
    assert factory.call_args.kwargs == {
        "connection_timeout": 3,
        "read_timeout": 3,
        "retry_total": 0,
    }
    assert "Azure Blob Storage" in str(info.value)
    assert "credential-canary" not in str(info.value)
    assert info.value.__suppress_context__


@pytest.mark.parametrize(
    "relative",
    [
        "persistent_agent_blob_table/function_app.py",
        "production_persistent_agent/function_app.py",
        "managed_identity_storage/function_app.py",
        "e2e_app/function_app.py",
        "e2e_app/lock_graph.py",
        "e2e_durable_app/function_app.py",
        "existing_function_app/reference_function_app.py",
    ],
)
@pytest.mark.parametrize("identity", [False, True])
def test_storage_client_defaults_are_bounded_when_settings_present(
    relative: str, identity: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: configured storage with narrow SDK seams replacing external I/O.
    for name in ("AZURE_STORAGE_CONNECTION_STRING", "AzureWebJobsStorage"):
        monkeypatch.setenv(name, "UseDevelopmentStorage=true")
    if identity or relative.startswith("existing_function_app"):
        monkeypatch.setenv("AZURE_STORAGE_BLOB_ACCOUNT_URL", "https://blob.invalid")
        monkeypatch.setenv("AZURE_TABLE_ENDPOINT", "https://table.invalid")
    monkeypatch.setenv("LANGGRAPH_BLOB_CONTAINER", "test-container")
    monkeypatch.setenv("REFERENCE_TENANT", "00000000-0000-0000-0000-000000000001")
    monkeypatch.setenv("LANGGRAPH_ENABLE_PLATFORM", "true")
    client = Mock()
    blob_factory = Mock(return_value=client)
    table_factory = Mock(return_value=Mock())
    blob_factory.from_connection_string = blob_factory
    table_factory.from_connection_string = table_factory
    import azure.storage.blob

    monkeypatch.setattr(azure.storage.blob, "ContainerClient", blob_factory)
    import azure.data.tables

    monkeypatch.setattr(azure.data.tables, "TableClient", table_factory)
    monkeypatch.setattr(azure_blob, "AzureBlobCheckpointSaver", lambda **kwargs: InMemorySaver())
    monkeypatch.setattr(
        locks, "AzureBlobLeaseThreadLock", lambda **kwargs: locks.InProcessThreadLock()
    )
    # When: the complete app/graph is built.
    module = load(relative)
    if relative.startswith("e2e_app/function_app"):
        assert "e2e_lock_agent" in module.langgraph_app._registrations
    # Then: both auth paths use short connection/read budgets without retries.
    for call in blob_factory.call_args_list + table_factory.call_args_list:
        assert all(
            call.kwargs[key] == value
            for key, value in (("connection_timeout", 3), ("read_timeout", 3), ("retry_total", 0))
        )
    assert blob_factory.called


@pytest.mark.parametrize(
    "relative",
    [
        "production_persistent_agent/function_app.py",
        "managed_identity_storage/function_app.py",
    ],
)
def test_table_bootstrap_failure_retains_warning_without_secret(
    relative: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Given: Blob is available but the optional Table bootstrap fails.
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    monkeypatch.setenv("LANGGRAPH_AUTO_CREATE_STORAGE", "true")
    monkeypatch.setenv("LANGGRAPH_ENABLE_PLATFORM", "true")
    monkeypatch.setenv("LANGGRAPH_ENABLE_DISTRIBUTED_LOCK", "false")
    blob = Mock()
    table = Mock()
    table.create_table.side_effect = ServiceRequestError("credential-canary")
    factory = Mock(return_value=table)
    monkeypatch.setattr(ContainerClient, "from_connection_string", Mock(return_value=blob))
    monkeypatch.setattr(TableClient, "from_connection_string", factory)
    monkeypatch.setattr(azure_blob, "AzureBlobCheckpointSaver", lambda **kwargs: InMemorySaver())
    # When: auto-create runs during startup.
    with caplog.at_level(logging.WARNING):
        module = load(relative)
    # Then: startup tolerance is unchanged, with bounded calls and safe diagnostics.
    assert module.app.get_functions()
    assert "Azure Table Storage" in caplog.text
    assert "credential-canary" not in caplog.text
    assert factory.call_args.kwargs == {
        "connection_timeout": 3,
        "read_timeout": 3,
        "retry_total": 0,
    }


@pytest.mark.parametrize("example", ["service_bus_agent", "service_bus_sessions"])
@pytest.mark.parametrize(
    "setting", ["ServiceBusConnection", "ServiceBusConnection__fullyQualifiedNamespace"]
)
def test_service_bus_accepts_existing_connection_modes(
    example: str, setting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: either the secret connection setting or the identity binding prefix.
    monkeypatch.setenv(setting, "configured")
    # When: the app is imported without a broker probe.
    module = load(f"{example}/function_app.py")
    # Then: trigger discovery retains the connection setting name.
    bindings = [
        binding
        for function in module.app.get_functions()
        for binding in function.get_bindings_dict()["bindings"]
    ]
    assert any(binding.get("connection") == "ServiceBusConnection" for binding in bindings)


def test_cosmos_valid_settings_reach_existing_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given: configured endpoint/key and the existing factory replaced at its network boundary.
    monkeypatch.setenv("AZURE_COSMOS_ENDPOINT", "https://cosmos.invalid")
    monkeypatch.setenv("COSMOS_KEY", "key-canary")
    factory = Mock(return_value=InMemorySaver())
    monkeypatch.setattr(cosmos, "create_cosmos_checkpointer", factory)
    # When: the app is built.
    load("cosmos_checkpoint_azure/function_app.py")
    # Then: no unsupported timeout arguments or changed credential convention are invented.
    factory.assert_called_once_with(
        endpoint="https://cosmos.invalid",
        key="key-canary",
        database_name="langgraph",
        container_name="checkpoints",
    )


@pytest.mark.parametrize(
    "relative", ["maintenance_timer/function_app.py", "e2e_durable_app/graph.py"]
)
def test_lazy_storage_setting_is_actionable_on_first_use(relative: str) -> None:
    # Given: an imported lazy example with no storage setting.
    module = load(relative)
    # When: its existing first-use factory runs.
    with pytest.raises(RuntimeError) as info:
        if relative.startswith("maintenance"):
            module._build_thread_store()
        else:
            module.evidence_container()
    # Then: the dependency can be configured without exposing any setting value.
    assert "local.settings.json" in str(info.value)
    assert "Function App settings" in str(info.value)


def test_optional_e2e_wiring_retains_baseline_and_names_missing_setting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Given: optional lock wiring without host storage.
    # When: the app imports under its existing baseline-preserving handler.
    with caplog.at_level(logging.ERROR):
        module = load("e2e_app/function_app.py")
    # Then: the baseline still exports and the missing setting is diagnosed in logs.
    assert module.app.get_functions()
    assert "AzureWebJobsStorage is not set or is empty" in caplog.text
    assert "local.settings.json" in caplog.text
