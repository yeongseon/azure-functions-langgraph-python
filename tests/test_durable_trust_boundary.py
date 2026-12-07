"""Pin the Durable trust boundary: app-wide host auth, fail closed with ``authorize`` (#1227).

Invoke registered handlers with in-process clients: this does not exercise host
key enforcement or prove that a multi-principal deployment is safe.
"""

from __future__ import annotations

from inspect import unwrap
import json

import azure.functions as func
import pytest

from azure_functions_langgraph import LangGraphApp
from tests.test_durable import FakeDurableClient, FakeGraph, FakeStatus, _Enum


def test_durable_routes_refuse_to_build_with_native_authorizer() -> None:
    # Given: a native policy; run records carry no principal, so poll/cancel
    # ownership cannot be expressed with the existing authorize contract.
    app = LangGraphApp(async_runs="durable", authorize=lambda _context: False)
    app.register(FakeGraph(), name="agent")

    # When / Then: building fails closed instead of silently serving the routes.
    with pytest.raises(ValueError, match="cannot be combined with authorize"):
        _ = app.function_app


@pytest.mark.parametrize(
    ("handler_name", "method", "path", "expected_status", "expected_calls"),
    [
        ("aflg_durable_create_run", "POST", "graphs/agent/runs", 202, (1, 0)),
        ("aflg_durable_get_run", "GET", "runs/r1", 200, (0, 0)),
        ("aflg_durable_cancel_run", "POST", "runs/r1/cancel", 202, (0, 1)),
    ],
)
async def test_registered_durable_routes_unchanged_without_authorizer(
    handler_name: str,
    method: str,
    path: str,
    expected_status: int,
    expected_calls: tuple[int, int],
) -> None:
    # Given: no native policy (authorize=None) and a known in-flight run.
    pytest.importorskip("azure.durable_functions")
    app = LangGraphApp(async_runs="durable")
    app.register(FakeGraph(), name="agent")
    handlers = {
        f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
    }
    client = FakeDurableClient(status=FakeStatus(_Enum("Running")))
    request = func.HttpRequest(
        method=method,
        url=f"http://localhost/api/{path}",
        route_params={"name": "agent", "run_id": "r1"},
        body=b'{"run_id": "r1", "input": {}}',
    )

    # When: the registered app handler runs with an already-injected client.
    response = await unwrap(handlers[handler_name])(request, client)

    # Then: lifecycle behavior is unchanged.
    assert response.status_code == expected_status
    assert json.loads(response.get_body())["run_id"] == "r1"
    assert (len(client.started), len(client.terminated)) == expected_calls
