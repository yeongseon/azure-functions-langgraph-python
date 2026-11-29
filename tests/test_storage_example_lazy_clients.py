from unittest.mock import Mock

import pytest

from tests.test_storage_example_startup import ContainerClient, TableClient, load
from tests.test_storage_example_startup import settings as settings


@pytest.mark.parametrize(
    "relative", ["maintenance_timer/function_app.py", "e2e_durable_app/graph.py"]
)
def test_lazy_clients_are_bounded_on_first_use(
    relative: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: configured lazy storage and a narrow SDK client factory.
    monkeypatch.setenv("AZURE_TABLE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    monkeypatch.setenv("AzureWebJobsStorage", "UseDevelopmentStorage=true")
    factory = Mock(return_value=Mock())
    monkeypatch.setattr(TableClient, "from_connection_string", factory)
    monkeypatch.setattr(ContainerClient, "from_connection_string", factory)
    module = load(relative)
    # When: the existing first-use factory runs.
    if relative.startswith("maintenance"):
        module._build_thread_store()
    else:
        module.evidence_container()
    # Then: the external client has explicit connection/read and retry budgets.
    assert factory.call_args.kwargs == {
        "connection_timeout": 3,
        "read_timeout": 3,
        "retry_total": 0,
    }


def test_topology_storage_requires_setting_and_bounds_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given: an imported topology payload and offline SDK clients.
    module = load("e2e_topology_app/topology_app.py")
    blob = Mock(return_value=Mock(spec=ContainerClient))
    table = Mock(return_value=Mock())
    monkeypatch.setattr(ContainerClient, "from_connection_string", blob)
    monkeypatch.setattr(TableClient, "from_connection_string", table)
    # When: building without the setting fails, while configured wiring succeeds.
    with pytest.raises(RuntimeError, match="AzureWebJobsStorage.*local.settings.json"):
        module.create_app({})
    module.create_app({"AzureWebJobsStorage": "UseDevelopmentStorage=true"})
    # Then: both Blob clients and the Table client bound network waits.
    assert len(blob.call_args_list) == 2
    assert table.called
    for call in blob.call_args_list + table.call_args_list:
        assert call.kwargs == {"connection_timeout": 3, "read_timeout": 3, "retry_total": 0}
