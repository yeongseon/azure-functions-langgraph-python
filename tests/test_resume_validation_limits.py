"""Request limits run before recursive validation and never echo payload keys."""

from __future__ import annotations

import json
import logging

from pydantic import JsonValue, ValidationError
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._validation import sanitized_validation_errors
from azure_functions_langgraph.platform.contracts import RunCreate
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from tests.test_native_resume import approval_graph, invoke


@pytest.fixture(params=[LangGraphApp, StreamingLangGraphApp])
def app(request: pytest.FixtureRequest) -> LangGraphApp | StreamingLangGraphApp:
    if request.param is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    result: LangGraphApp | StreamingLangGraphApp = request.param()
    return result


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), {"answer": [float("-inf")]}])
async def test_nonfinite_resume_is_rejected_before_execution(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, value: JsonValue
) -> None:
    graph = approval_graph()
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "t"}}
    await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode)

    response = await invoke(app, {"command": {"resume": value}, "config": config}, async_mode)

    # Some Functions SDK versions reject these constants while decoding JSON.
    assert response.status_code in {400, 422}
    snapshot = graph.get_state({"configurable": {"thread_id": "t"}})
    assert snapshot.values == {"status": "pending"}
    assert snapshot.next == ("approve",)


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("native_json", [False, True])
@pytest.mark.parametrize("operation", ["invoke", "stream"])
async def test_deep_resume_returns_safe_depth_error(
    app: LangGraphApp | StreamingLangGraphApp,
    async_mode: bool,
    native_json: bool,
    operation: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Given a payload deeper than both the admission and Pydantic recursion limits.
    app.register(approval_graph(), "approval", async_mode=async_mode, native_json=native_json)
    value: JsonValue = "private-value"
    for _ in range(300):
        value = {"private-client-key": value}

    # When the real registered invoke route parses it with debug logging enabled.
    with caplog.at_level(logging.DEBUG):
        response = await invoke(
            app,
            {"command": {"resume": value}, "config": {"configurable": {"thread_id": "t"}}},
            async_mode,
            operation,
        )

    # Then the configured depth error wins without leaking client keys or values.
    assert response.status_code == 400
    assert "maximum nesting depth" in json.loads(response.get_body())["detail"]
    assert "private-client-key" not in response.get_body().decode() + caplog.text
    assert "private-value" not in response.get_body().decode() + caplog.text


def test_platform_command_error_retains_main_location() -> None:
    with pytest.raises(ValidationError) as caught:
        RunCreate.model_validate({"assistant_id": "graph", "command": []})

    assert sanitized_validation_errors(caught.value) == [{"loc": ["command"], "type": "dict_type"}]


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("native_json", [False, True])
async def test_recursive_resume_validation_redacts_locations(
    app: LangGraphApp | StreamingLangGraphApp,
    async_mode: bool,
    native_json: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Given an intentionally higher application limit than Pydantic's recursion limit.
    app.max_input_depth = 500
    app.register(approval_graph(), "approval", async_mode=async_mode, native_json=native_json)
    value: JsonValue = False
    for _ in range(300):
        value = {"private-client-key": value}

    # When recursive type validation rejects the otherwise admitted structure.
    with caplog.at_level(logging.DEBUG):
        response = await invoke(
            app,
            {"command": {"resume": value}, "config": {"configurable": {"thread_id": "t"}}},
            async_mode,
        )

    # Then locations contain only the fixed envelope path.
    assert response.status_code == 422
    assert all(
        item["loc"] == ["body", "command"] for item in json.loads(response.get_body())["detail"]
    )
    assert "private-client-key" not in response.get_body().decode() + caplog.text
