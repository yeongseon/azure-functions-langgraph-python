from unittest.mock import Mock

import pytest

from tests.test_storage_example_startup import TableClient, load
from tests.test_storage_example_startup import settings as settings


@pytest.mark.parametrize("identity", [False, True])
def test_maintenance_client_uses_sdk_defaults(
    identity: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: either configured connection path with storage I/O replaced.
    module = load("maintenance_timer/function_app.py")
    factory = Mock(return_value=Mock())
    if identity:
        pytest.importorskip("azure.identity")
        monkeypatch.setenv("AZURE_TABLE_ENDPOINT", "https://table.invalid")
        import azure.data.tables

        monkeypatch.setattr(azure.data.tables, "TableClient", factory)
    else:
        monkeypatch.setenv("AZURE_TABLE_CONNECTION_STRING", "UseDevelopmentStorage=true")
        monkeypatch.setattr(TableClient, "from_connection_string", factory)
    # When: the existing lazy factory is first used, without adding a probe.
    module._build_thread_store()
    # Then: later maintenance calls retain the SDK's normal retry/timeouts.
    assert factory.called
    assert (
        not {"connection_timeout", "read_timeout", "retry_total"} & factory.call_args.kwargs.keys()
    )
