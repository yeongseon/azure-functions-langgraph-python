from unittest.mock import Mock

import pytest
import requests

from tests.test_storage_example_startup import ContainerClient, ServiceRequestError, TableClient

RequestsTransport = pytest.importorskip("azure.core.pipeline.transport").RequestsTransport


@pytest.mark.parametrize("operation", ["exists", "create_container", "create_table"])
def test_sdk_honors_per_call_probe_options_without_changing_client_defaults(operation: str) -> None:
    # Given: real SDK clients with default configuration and an offline requests session.
    session = Mock(spec=requests.Session)
    session.request.side_effect = requests.ConnectionError("offline transport")
    transport = RequestsTransport(session=session, session_owner=False)
    if operation == "create_table":
        client = TableClient.from_connection_string(
            "UseDevelopmentStorage=true", "probe", transport=transport
        )
    else:
        client = ContainerClient.from_connection_string(
            "UseDevelopmentStorage=true", "probe", transport=transport
        )
    before = (transport.connection_config.timeout, transport.connection_config.read_timeout)
    # When: the one-time probe is given request-local options.
    with pytest.raises(ServiceRequestError):
        getattr(client, operation)(connection_timeout=3, read_timeout=3, retry_total=0)
    # Then: the SDK makes one bounded attempt without mutating the client's defaults.
    session.request.assert_called_once()
    assert session.request.call_args.kwargs["timeout"] == (3, 3)
    assert (transport.connection_config.timeout, transport.connection_config.read_timeout) == before
    assert before != (3, 3)
