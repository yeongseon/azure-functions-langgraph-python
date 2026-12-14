from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import azure.functions as func
from pydantic import BaseModel, JsonValue, RootModel
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._native_json import NativeJsonInvokeRequest
from azure_functions_langgraph.contracts import (
    build_invoke_request_model,
    build_invoke_response_model,
)
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from tests.conftest import assert_schema_reference
from tests.test_native_resume import approval_graph, invoke


class JsonGraph:
    def stream(
        self, input: JsonValue, config: dict[str, JsonValue], stream_mode: str
    ) -> Iterator[JsonValue]:
        yield input

    async def astream(
        self, input: JsonValue, config: dict[str, JsonValue], stream_mode: str
    ) -> AsyncIterator[JsonValue]:
        yield input

    def invoke(self, input: JsonValue, config: dict[str, JsonValue] | None = None) -> JsonValue:
        return input

    async def ainvoke(
        self, input: JsonValue, config: dict[str, JsonValue] | None = None
    ) -> JsonValue:
        return input

    def get_state(self, config: dict[str, JsonValue]) -> SimpleNamespace:
        return SimpleNamespace(values=6, next=(), metadata=None)

    async def aget_state(self, config: dict[str, JsonValue]) -> SimpleNamespace:
        return self.get_state(config)


@pytest.fixture(params=[LangGraphApp, StreamingLangGraphApp], ids=["classic", "streaming"])
def app(request: pytest.FixtureRequest) -> LangGraphApp | StreamingLangGraphApp:
    if request.param is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    result: LangGraphApp | StreamingLangGraphApp = request.param()
    return result


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("operation", ["invoke", "stream"])
@pytest.mark.parametrize("value", [3, [1, False, None], {"value": 2}, None, False, 0, "hello", []])
async def test_native_json_preserves_input_and_output(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, value: JsonValue, operation: str
) -> None:
    # Given an opted-in structural graph with no version keyword (LangGraph floor contract).
    app.register(JsonGraph(), "approval", native_json=True, async_mode=async_mode)
    # When a JSON value crosses the registered invoke handler.
    response = await invoke(app, {"input": value}, async_mode, operation)
    # Then its value and JSON type survive unchanged, including false and zero.
    assert response.status_code == 200
    if operation == "stream":
        frame, terminal, trailing = response.get_body().decode().split("\n\n")
        assert terminal == "event: end\ndata: {}"
        assert trailing == ""
        output = json.loads(frame.removeprefix("event: data\ndata: "))
    else:
        output = json.loads(response.get_body())["output"]
    assert output == value
    assert type(output) is type(value)


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"input": None, "command": {"resume": False}},
        {"input": 0, "command": None},
        {"command": None},
    ],
)
async def test_native_json_requires_exactly_one_key(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, body: dict[str, JsonValue]
) -> None:
    app.register(JsonGraph(), "approval", native_json=True, async_mode=async_mode)
    response = await invoke(app, body, async_mode)
    assert response.status_code == 422
    assert all(set(item) == {"loc", "type"} for item in json.loads(response.get_body())["detail"])


@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_json_retains_resume_command(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    graph = approval_graph()
    app.register(graph, "approval", native_json=True, async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "native-json"}}
    paused = await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode)
    saved = graph.get_state({"configurable": {"thread_id": "native-json"}}).tasks[0].interrupts[0]
    assert json.loads(paused.get_body())["output"]["__interrupt__"] == [
        {"value": saved.value, "id": saved.id}
    ]
    response = await invoke(app, {"command": {"resume": False}, "config": config}, async_mode)
    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"status": "rejected"}}


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("native_json, expected", [(False, {}), (True, 6)])
async def test_state_values_follow_registration_contract(
    async_mode: bool, native_json: bool, expected: JsonValue
) -> None:
    app = LangGraphApp()
    app.register(JsonGraph(), "json", native_json=native_json, async_mode=async_mode)
    handler = next(
        f.get_user_function()
        for f in app.function_app.get_functions()
        if f.get_function_name() == "aflg_json_state"
    )
    request = func.HttpRequest(
        method="GET", url="/state", body=b"", route_params={"thread_id": "t"}
    )
    response = await handler(request) if async_mode else handler(request)
    assert response.status_code == 200
    assert json.loads(response.get_body())["values"] == expected


@pytest.mark.parametrize("async_mode", [False, True])
async def test_default_scalar_input_stays_rejected(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    app.register(JsonGraph(), "approval", async_mode=async_mode)
    response = await invoke(app, {"input": 3}, async_mode)
    assert response.status_code == 422


class ScalarGraph(JsonGraph):
    def invoke(self, input: JsonValue, config: dict[str, JsonValue] | None = None) -> int:
        return 6

    async def ainvoke(self, input: JsonValue, config: dict[str, JsonValue] | None = None) -> int:
        return 6


@pytest.mark.parametrize("async_mode", [False, True])
async def test_default_scalar_output_stays_wrapped(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    app.register(ScalarGraph(), "approval", async_mode=async_mode)
    response = await invoke(app, {"input": {}}, async_mode)
    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"result": "6"}}


def test_native_envelope_serialization_retains_explicit_null() -> None:
    request = NativeJsonInvokeRequest(input=None)
    assert json.loads(request.model_dump_json(exclude_unset=True)) == {"input": None}


class Payload(BaseModel):
    value: int


@pytest.mark.parametrize("input_model", [None, Payload, RootModel[int]])
def test_native_openapi_excludes_alternative_key_and_preserves_refs(
    input_model: type[BaseModel] | None,
) -> None:
    schema = build_invoke_request_model(input_model, native_json=True).model_json_schema()
    assert schema["oneOf"][0]["required"] == ["input"]
    assert schema["oneOf"][0]["not"] == {"required": ["command"]}
    assert schema["oneOf"][1]["required"] == ["command", "config"]
    assert schema["oneOf"][1]["not"] == {"required": ["input"]}
    if input_model is not None:
        assert_schema_reference(
            schema["properties"]["input"]["anyOf"][0],
            f"#/$defs/{input_model.__name__.replace('[', '_').replace(']', '_')}",
            "Input to the graph",
        )
        response = build_invoke_response_model(input_model, native_json=True).model_json_schema()
        assert_schema_reference(
            response["properties"]["output"],
            f"#/$defs/{input_model.__name__.replace('[', '_').replace(']', '_')}",
            "Graph output state",
        )


@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_json_reuses_config_admission(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    app.register(JsonGraph(), "approval", native_json=True, async_mode=async_mode)
    response = await invoke(
        app, {"input": 0, "config": {"configurable": {"checkpoint_id": "not-allowed"}}}, async_mode
    )
    assert response.status_code == 400


@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_json_preserves_v2_graph_output(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    # Given an actual upstream graph; the declared LangGraph floor predates v2.
    graph = approval_graph()
    require_v2_output()
    app.register(graph, "approval", native_json=True, async_mode=async_mode)
    # When v2 pauses at an interrupt.
    response = await invoke(
        app,
        {
            "input": {"status": "pending"},
            "config": {"configurable": {"thread_id": "v2"}},
            "version": "v2",
        },
        async_mode,
    )
    # Then GraphOutput remains an object with structured interrupt leaves.
    output = json.loads(response.get_body())["output"]
    assert response.status_code == 200
    assert output["value"] == {"status": "pending"}
    saved = graph.get_state({"configurable": {"thread_id": "v2"}}).tasks[0].interrupts[0]
    assert output["interrupts"] == [{"value": saved.value, "id": saved.id}]


def require_v2_output() -> None:
    import langgraph.types

    if not hasattr(langgraph.types, "GraphOutput"):
        pytest.skip("Installed LangGraph does not expose GraphOutput")


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_native_json_floor_rejects_explicit_unsupported_version(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, version: Literal["v1", "v2"]
) -> None:
    app.register(JsonGraph(), "approval", native_json=True, async_mode=async_mode)
    response = await invoke(app, {"input": 3, "version": version}, async_mode)
    assert response.status_code == 422


def test_native_openapi_key_exclusivity_matches_fixture() -> None:
    schema = NativeJsonInvokeRequest.model_json_schema()
    fixture = json.loads(
        (Path(__file__).parent / "fixtures/native_json_invoke.json").read_text(encoding="utf-8")
    )
    assert [
        {"required": branch["required"], "not": branch["not"]} for branch in schema["oneOf"]
    ] == fixture
