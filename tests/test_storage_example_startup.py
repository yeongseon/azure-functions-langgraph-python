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
from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore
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
    ("production_persistent_agent/function_app.py", "AZURE_STORAGE_CONNECTION_STRING"),
    ("production_persistent_agent/function_app.py", "AZURE_COSMOS_ENDPOINT"),
    ("production_persistent_agent/function_app.py", "COSMOS_KEY"),
    ("service_bus_agent/function_app.py", "ServiceBusConnection"),
)


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    monkeypatch.delenv("LANGGRAPH_CHECKPOINT_BACKEND", raising=False)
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
    if missing in ("AZURE_COSMOS_ENDPOINT", "COSMOS_KEY"):
        monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", "cosmos")
    elif relative.startswith("production_persistent"):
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
    ["production_persistent_agent/function_app.py"],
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
    assert factory.call_args.kwargs == {}
    assert client.exists.call_args.kwargs == {
        "connection_timeout": 3,
        "read_timeout": 3,
        "retry_total": 0,
    }
    assert "Azure Blob Storage" in str(info.value)
    assert "credential-canary" not in str(info.value)
    assert info.value.__suppress_context__


@pytest.mark.parametrize(
    "relative",
    ["production_persistent_agent/function_app.py"],
)
@pytest.mark.parametrize("identity", [False, True])
def test_only_startup_probes_are_bounded_and_shared_clients_retain_defaults(
    relative: str, identity: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: configured storage with narrow SDK seams replacing external I/O.
    for name in ("AZURE_STORAGE_CONNECTION_STRING", "AzureWebJobsStorage"):
        monkeypatch.setenv(name, "UseDevelopmentStorage=true")
    if identity:
        pytest.importorskip("azure.identity")
        monkeypatch.setenv("AZURE_STORAGE_BLOB_ACCOUNT_URL", "https://blob.invalid")
        monkeypatch.setenv("AZURE_TABLE_ENDPOINT", "https://table.invalid")
    monkeypatch.setenv("LANGGRAPH_BLOB_CONTAINER", "test-container")
    monkeypatch.setenv("REFERENCE_TENANT", "00000000-0000-0000-0000-000000000001")
    monkeypatch.setenv("LANGGRAPH_ENABLE_PLATFORM", "true")
    monkeypatch.setenv("LANGGRAPH_AUTO_CREATE_STORAGE", "true")
    client = Mock()
    client.exists.return_value = False
    table = Mock()
    blob_factory = Mock(return_value=client)
    table_factory = Mock(return_value=table)
    blob_factory.from_connection_string = blob_factory
    table_factory.from_connection_string = table_factory
    import azure.storage.blob

    monkeypatch.setattr(azure.storage.blob, "ContainerClient", blob_factory)
    import azure.data.tables

    monkeypatch.setattr(azure.data.tables, "TableClient", table_factory)
    saver_factory = Mock(return_value=InMemorySaver())
    lock_factory = Mock(return_value=locks.InProcessThreadLock())
    store_factory = Mock(return_value=Mock())
    monkeypatch.setattr(azure_blob, "AzureBlobCheckpointSaver", saver_factory)
    monkeypatch.setattr(locks, "AzureBlobLeaseThreadLock", lock_factory)
    monkeypatch.setattr(AzureTableThreadStore, "from_table_client", store_factory)
    # When: the complete app/graph is built.
    module = load(relative)
    # Then: only bootstrap calls carry budgets; shared clients preserve SDK defaults.
    for call in blob_factory.call_args_list + table_factory.call_args_list:
        assert not {"connection_timeout", "read_timeout", "retry_total"} & call.kwargs.keys()
    for probe in (client.exists, client.create_container):
        probe.assert_called_once_with(connection_timeout=3, read_timeout=3, retry_total=0)
    saver_factory.assert_called_once_with(container_client=client)
    store_factory.assert_called_once_with(table_client=table)
    lock_factory.assert_called_once_with(container_client=client)
    table.create_table.assert_called_once_with(connection_timeout=3, read_timeout=3, retry_total=0)
    assert module.app.get_functions()


@pytest.mark.parametrize(
    "relative",
    ["production_persistent_agent/function_app.py"],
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
    assert factory.call_args.kwargs == {}
    assert table.create_table.call_args.kwargs == {
        "connection_timeout": 3,
        "read_timeout": 3,
        "retry_total": 0,
    }


@pytest.mark.parametrize(
    "setting", ["ServiceBusConnection", "ServiceBusConnection__fullyQualifiedNamespace"]
)
def test_service_bus_accepts_existing_connection_modes(
    setting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: either the secret connection setting or the identity binding prefix.
    monkeypatch.setenv(setting, "configured")
    # When: the app is imported without a broker probe.
    module = load("service_bus_agent/function_app.py")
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
    monkeypatch.setenv("LANGGRAPH_CHECKPOINT_BACKEND", "cosmos")
    monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "inprocess")
    factory = Mock(return_value=InMemorySaver())
    monkeypatch.setattr(cosmos, "create_cosmos_checkpointer", factory)
    # When: the app is built.
    load("production_persistent_agent/function_app.py")
    # Then: no unsupported timeout arguments or changed credential convention are invented.
    factory.assert_called_once_with(
        endpoint="https://cosmos.invalid",
        key="key-canary",
        database_name="langgraph",
        container_name="checkpoints",
    )


def test_lazy_storage_setting_is_actionable_on_first_use() -> None:
    # Given: an imported lazy example with no storage setting.
    module = load("maintenance_timer/function_app.py")
    # When: its existing first-use factory runs.
    with pytest.raises(RuntimeError) as info:
        module._build_thread_store()
    # Then: the dependency can be configured without exposing any setting value.
    assert "local.settings.json" in str(info.value)
    assert "Function App settings" in str(info.value)


@pytest.mark.parametrize("present", ["AZURE_STORAGE_BLOB_ACCOUNT_URL", "AZURE_TABLE_ENDPOINT"])
def test_partial_managed_identity_config_is_rejected_for_platform(
    present: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: only one of the two Managed Identity endpoints plus a secret connection string.
    pytest.importorskip("azure.identity")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    monkeypatch.setenv(present, "https://storage.invalid")
    monkeypatch.setenv("LANGGRAPH_ENABLE_PLATFORM", "true")
    monkeypatch.setattr(ContainerClient, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(ContainerClient, "from_connection_string", Mock())
    # When: the app is imported.
    with pytest.raises(RuntimeError) as info:
        load("production_persistent_agent/function_app.py")
    # Then: it refuses to fall back to the secret and names both identity settings.
    assert "Partial Managed Identity configuration" in str(info.value)
    assert "AZURE_STORAGE_BLOB_ACCOUNT_URL" in str(info.value)
    assert "AZURE_TABLE_ENDPOINT" in str(info.value)
