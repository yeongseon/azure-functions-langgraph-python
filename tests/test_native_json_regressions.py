from __future__ import annotations

import json
from types import SimpleNamespace

import azure.functions as func
from langchain_core.messages import AIMessage
from pydantic import JsonValue, RootModel, TypeAdapter, ValidationError
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._handlers import _state_response
from azure_functions_langgraph._native_json import NativeJsonInvokeRequest
from azure_functions_langgraph.contracts import build_invoke_request_model
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from tests.conftest import assert_schema_reference
from tests.test_native_json import JsonGraph
from tests.test_native_resume import approval_graph, invoke


@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_state_messages_use_legacy_json_encoder(async_mode: bool) -> None:
    message = AIMessage(content="saved answer")

    class MessageGraph(JsonGraph):
        def get_state(self, config: dict[str, JsonValue]) -> SimpleNamespace:
            return SimpleNamespace(values={"messages": [message]}, next=(), metadata=None)

    app = LangGraphApp()
    app.register(MessageGraph(), "messages", native_json=True, async_mode=async_mode)
    handler = next(
        f.get_user_function()
        for f in app.function_app.get_functions()
        if f.get_function_name() == "aflg_messages_state"
    )
    request = func.HttpRequest(
        method="GET", url="/state", body=b"", route_params={"thread_id": "saved"}
    )
    response = await handler(request) if async_mode else handler(request)
    expected = _state_response({"messages": [message]}, [], None)
    assert response.status_code == expected.status_code == 200
    assert json.loads(response.get_body()) == json.loads(expected.get_body())


def test_custom_root_input_schema_accepts_null_continuation() -> None:
    model = build_invoke_request_model(RootModel[int], native_json=True)
    assert NativeJsonInvokeRequest.model_validate({"input": None}).input is None
    branches = model.model_json_schema()["properties"]["input"]["anyOf"]
    assert_schema_reference(branches[0], "#/$defs/RootModel_int_", "Input to the graph")
    assert branches[1] == {"type": "null"}


@pytest.mark.parametrize("transport", [LangGraphApp, StreamingLangGraphApp])
@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("limit, expected", [(500, 200), (260, 400), (261, 200)])
async def test_deep_input_obeys_configured_depth_not_pydantic_limit(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp],
    async_mode: bool,
    limit: int,
    expected: int,
) -> None:
    if transport is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    value: JsonValue = 0
    for _ in range(260):
        value = {"private-property-name": value}
    app = transport(max_input_depth=limit)
    app.register(JsonGraph(), "approval", native_json=True, async_mode=async_mode)
    response = await invoke(app, {"input": value}, async_mode)
    assert response.status_code == expected
    if expected != 200:
        assert "private-property-name" not in response.get_body().decode()


def test_invalid_nested_python_value_has_no_property_names_in_location() -> None:
    with pytest.raises(ValidationError) as error:
        NativeJsonInvokeRequest.model_validate({"input": {"private-property-name": {1}}})
    assert error.value.errors(include_input=False)[0]["loc"] == ("input",)


def test_native_input_schema_retains_json_value_definition() -> None:
    schema = NativeJsonInvokeRequest.model_json_schema()
    assert_schema_reference(
        schema["properties"]["input"]["anyOf"][0],
        "#/$defs/JsonValue",
        "JSON input, including null continuation",
    )
    assert schema["$defs"]["JsonValue"] == TypeAdapter(JsonValue).json_schema()


def test_v2_test_skips_kwargs_only_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    import langgraph.types

    import tests.test_native_json as tests

    monkeypatch.delattr(langgraph.types, "GraphOutput", raising=False)
    with pytest.raises(pytest.skip.Exception):
        tests.require_v2_output()


@pytest.mark.parametrize("transport", [LangGraphApp, StreamingLangGraphApp])
@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_json_disabled_checkpoint_rejects_command(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp], async_mode: bool
) -> None:
    if transport is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    app = transport()
    graph = approval_graph().copy(update={"checkpointer": False})
    app.register(graph, "approval", native_json=True, async_mode=async_mode)

    response = await invoke(
        app,
        {"command": {"resume": False}, "config": {"configurable": {"thread_id": "disabled"}}},
        async_mode,
    )

    assert response.status_code == 422
