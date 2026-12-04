from __future__ import annotations

from _thread import LockType
from dataclasses import dataclass, field
import json
import subprocess
import sys
from threading import Lock
from types import SimpleNamespace

import azure.functions as func
from langchain_core.messages import AIMessage
from langgraph.types import Interrupt
from pydantic import AliasChoices, Field, JsonValue, RootModel, TypeAdapter, ValidationError
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._handlers import _state_response
from azure_functions_langgraph._json import dumps_native_invoke
from azure_functions_langgraph._native_json import NativeJsonInvokeRequest
from azure_functions_langgraph.contracts import build_invoke_request_model
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from tests.conftest import assert_schema_reference
from tests.test_native_json import JsonGraph
from tests.test_native_resume import approval_graph, invoke


def test_dataclass_prompt_conversion_preserves_container_cycles() -> None:
    prompt: list[JsonValue] = []
    prompt.append(prompt)

    with pytest.raises(ValueError, match="Circular reference"):
        dumps_native_invoke(Interrupt(value=prompt, id="cycle"), dataclass_prompts=True)


def test_dataclass_prompt_conversion_keeps_distinct_nested_values() -> None:
    @dataclass(frozen=True, slots=True)
    class Prompt:
        labels: list[int]

    prompt = [Prompt([index]) for index in range(6)]

    encoded = dumps_native_invoke(Interrupt(value=prompt, id="labels"), dataclass_prompts=True)

    assert json.loads(encoded) == {
        "value": [{"labels": [index]} for index in range(6)],
        "id": "labels",
    }


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("private", ["private-secret", Lock()], ids=["hidden", "uncopyable"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["ordinary", "paused"])
async def test_native_nested_dataclass_keeps_ordinary_wire_bytes(
    async_mode: bool, private: str | LockType, interrupted: bool
) -> None:
    # Given ordinary output with a hidden field, optionally beside an interrupt.
    @dataclass(frozen=True, slots=True)
    class Item:
        value: int
        private: str | LockType = field(repr=False)

    item = Item(7, private)
    output: dict[str, list[Item] | tuple[Interrupt, ...]] = {"items": [item]}
    expected: dict[str, JsonValue] = {"items": [str(item)]}
    if interrupted:
        output["__interrupt__"] = (Interrupt(value={"answer": False}, id="approval"),)
        expected["__interrupt__"] = [{"value": {"answer": False}, "id": "approval"}]

    class Graph:
        def invoke(
            self, input: JsonValue, config: dict[str, JsonValue] | None = None
        ) -> dict[str, list[Item] | tuple[Interrupt, ...]]:
            return output

        async def ainvoke(
            self, input: JsonValue, config: dict[str, JsonValue] | None = None
        ) -> dict[str, list[Item] | tuple[Interrupt, ...]]:
            return output

    app = LangGraphApp()
    app.register(Graph(), "approval", native_json=True, async_mode=async_mode)

    # When the registered HTTP handler serializes the graph result.
    response = await invoke(app, {"input": {}}, async_mode)

    # Then neither private-field expansion nor deep-copying changes the prior response.
    assert response.status_code == 200
    assert response.get_body() == json.dumps({"output": expected}).encode()


@pytest.mark.parametrize(
    "app_class", [LangGraphApp, StreamingLangGraphApp], ids=["classic", "streaming"]
)
@pytest.mark.parametrize("async_mode", [False, True])
async def test_native_preserves_dataclass_interrupt_prompt(
    app_class: type[LangGraphApp] | type[StreamingLangGraphApp], async_mode: bool
) -> None:
    if app_class is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")

    @dataclass(frozen=True)
    class Prompt:
        question: str

    class Graph:
        def invoke(
            self, input: JsonValue, config: dict[str, JsonValue] | None = None
        ) -> dict[str, tuple[Interrupt, ...]]:
            return {"__interrupt__": (Interrupt(value=Prompt("Continue?"), id="approval"),)}

        async def ainvoke(
            self, input: JsonValue, config: dict[str, JsonValue] | None = None
        ) -> dict[str, tuple[Interrupt, ...]]:
            return self.invoke(input, config)

    app = app_class()
    app.register(Graph(), "approval", native_json=True, async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body())["output"]["__interrupt__"] == [
        {"value": {"question": "Continue?"}, "id": "approval"}
    ]


@pytest.mark.parametrize(
    "setup", ["value = []; value.append(value)", "value = {}; value['x'] = value"]
)
def test_cyclic_python_input_is_rejected_without_hanging(setup: str) -> None:
    # A subprocess bounds the regression: the original iterative validator never returns.
    code = (
        "from azure_functions_langgraph._native_json import NativeJsonInvokeRequest\n"
        "from pydantic import ValidationError\n"
        f"{setup}\n"
        "try:\n"
        "    NativeJsonInvokeRequest.model_validate({'input': value})\n"
        "except ValidationError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('cyclic input accepted')\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, timeout=5)


def test_repeated_acyclic_container_is_valid_json() -> None:
    child: list[JsonValue] = [1]

    request = NativeJsonInvokeRequest.model_validate({"input": [child, child]})

    assert request.input == [[1], [1]]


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
    assert model.model_validate({"input": None}).model_dump()["input"] is None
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


@pytest.mark.parametrize("transport", [LangGraphApp, StreamingLangGraphApp])
@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), {"secret-key": float("-inf")}])
async def test_nonfinite_input_is_rejected_before_graph_execution(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp],
    async_mode: bool,
    value: JsonValue,
) -> None:
    if transport is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    calls: list[JsonValue] = []

    class RecordingGraph(JsonGraph):
        def invoke(self, input: JsonValue, config: dict[str, JsonValue] | None = None) -> JsonValue:
            calls.append(input)
            return 6

        async def ainvoke(
            self, input: JsonValue, config: dict[str, JsonValue] | None = None
        ) -> JsonValue:
            return self.invoke(input, config)

    app = transport()
    app.register(RecordingGraph(), "approval", native_json=True, async_mode=async_mode)

    response = await invoke(app, {"input": value}, async_mode)

    assert response.status_code in {400, 422}
    assert calls == []
    assert "secret-key" not in response.get_body().decode()


@pytest.mark.parametrize("by_alias", [False, True])
def test_native_json_schema_accepts_input_alias(by_alias: bool) -> None:
    class Aliased(NativeJsonInvokeRequest):
        input: JsonValue = Field(alias="payload")

    schema = Aliased.model_json_schema(by_alias=by_alias)

    name = "payload" if by_alias else "input"
    assert schema["oneOf"][0]["required"] == [name]
    assert schema["oneOf"][1]["not"] == {"required": [name]}


def test_native_json_schema_excludes_every_input_alias() -> None:
    class Aliased(NativeJsonInvokeRequest):
        input: JsonValue = Field(default=None, validation_alias=AliasChoices("payload", "data"))

    schema = Aliased.model_json_schema()

    assert schema["oneOf"][1]["not"] == {
        "anyOf": [{"required": ["payload"]}, {"required": ["data"]}]
    }
    for name in ("payload", "data"):
        with pytest.raises(ValidationError):
            Aliased.model_validate(
                {
                    name: 0,
                    "command": {"resume": False},
                    "config": {"configurable": {"thread_id": "t"}},
                }
            )
