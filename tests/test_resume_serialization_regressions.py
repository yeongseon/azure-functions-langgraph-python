from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
import json
from typing import Any, NamedTuple

from langgraph.types import Interrupt
from pydantic import JsonValue, field_serializer
from pydantic.dataclasses import dataclass as pydantic_dataclass
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._json import dumps, dumps_native_invoke
from azure_functions_langgraph.contracts import InvokeResponse
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from tests.test_native_resume import invoke


@pytest.fixture(params=[LangGraphApp, StreamingLangGraphApp])
def transport(request: pytest.FixtureRequest) -> type[LangGraphApp] | type[StreamingLangGraphApp]:
    if request.param is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    result: type[LangGraphApp] | type[StreamingLangGraphApp] = request.param
    return result


@dataclass(frozen=True, slots=True)
class InnerOutput:
    value: int


@dataclass(frozen=True, slots=True)
class OuterOutput:
    nested: InnerOutput


class DataclassGraph:
    def invoke(
        self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
    ) -> OuterOutput:
        return OuterOutput(InnerOutput(7))

    async def ainvoke(
        self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
    ) -> OuterOutput:
        return self.invoke(input, config)


@pytest.mark.parametrize("async_mode", [False, True])
async def test_nested_dataclass_output_keeps_object_shape(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp], async_mode: bool
) -> None:
    app = transport()
    app.register(DataclassGraph(), "approval", async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"nested": {"value": 7}}}


@pytest.mark.parametrize("async_mode", [False, True])
async def test_streaming_invoke_preserves_set_json_array(async_mode: bool) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")

    class SetGraph:
        def invoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> dict[str, set[int]]:
            return {"values": {7}}

        async def ainvoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> dict[str, set[int]]:
            return self.invoke(input, config)

    app = StreamingLangGraphApp()
    app.register(SetGraph(), "approval", async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"values": [7]}}


@pytest.mark.parametrize("key", ["__interrupt__", "interrupts"])
def test_interrupt_encoder_preserves_both_output_keys(key: str) -> None:
    interrupted = Interrupt(value={"answer": [False, 0]}, id="interrupt-id")

    output = json.loads(dumps_native_invoke({"output": {key: (interrupted,)}}))

    assert output == {"output": {key: [{"value": {"answer": [False, 0]}, "id": "interrupt-id"}]}}


class Coordinates(NamedTuple):
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class TupleOutput:
    point: Coordinates
    ordinary: tuple[int, int]


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("dataclass_output", [False, True])
async def test_tuple_outputs_preserve_prior_json_shape(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp],
    async_mode: bool,
    dataclass_output: bool,
) -> None:
    class TupleGraph:
        def invoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> TupleOutput | dict[str, tuple[int, int]]:
            if dataclass_output:
                return TupleOutput(Coordinates(3, 5), (7, 9))
            return {"point": Coordinates(3, 5), "ordinary": (7, 9)}

        async def ainvoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> TupleOutput | dict[str, tuple[int, int]]:
            return self.invoke(input, config)

    app = transport()
    app.register(TupleGraph(), "approval", async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"point": [3, 5], "ordinary": [7, 9]}}


class KeywordCoordinates(Coordinates):
    def __new__(cls, *, x: int, y: int) -> KeywordCoordinates:
        return super().__new__(cls, x, y)


@pydantic_dataclass(frozen=True)
class Price:
    amount: int

    @field_serializer("amount")
    def format_amount(self, amount: int) -> str:
        return f"${amount}"


@pydantic_dataclass(frozen=True)
class ReorderedValues:
    values: list[int]

    @field_serializer("values")
    def format_values(self, values: list[int]) -> list[str]:
        return [f"${value}" for value in reversed(values)]


@dataclass(frozen=True, slots=True)
class MixedOutput:
    values: list[Any]


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize(
    "case", ["keyword-tuple", "price", "set", "nested", "dataclass", "custom-list"]
)
async def test_ordinary_outputs_match_main_serialization(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp], async_mode: bool, case: str
) -> None:
    point = KeywordCoordinates(x=3, y=5)
    cases: dict[str, Any] = {
        "keyword-tuple": {"point": point},
        "price": {"price": Price(7)},
        "set": {"values": {7}},
        "nested": {"values": [{"price": Price(7), "point": point, "set": {9}}]},
        "dataclass": MixedOutput([Price(7), Coordinates(3, 5), {9}]),
        "custom-list": {"custom": ReorderedValues([3, 7])},
    }
    original = cases[case]
    if is_dataclass(original) and not isinstance(original, type):
        expected_output = asdict(original)
    else:
        expected_output = original
    if transport is StreamingLangGraphApp:
        expected = json.loads(InvokeResponse(output=expected_output).model_dump_json())
    else:
        expected = json.loads(dumps({"output": expected_output}))

    class Graph:
        def invoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> Any:
            return original

        async def ainvoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> Any:
            return original

    app = transport()
    app.register(Graph(), "approval", async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body()) == expected


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("key", ["__interrupt__", "interrupts", "dataclass-list"])
async def test_nested_interrupts_retain_exact_wire_shape(
    transport: type[LangGraphApp] | type[StreamingLangGraphApp], async_mode: bool, key: str
) -> None:
    interrupted = Interrupt(value={"answer": [False, 0]}, id="stable-id")
    original = MixedOutput([interrupted]) if key == "dataclass-list" else {key: [interrupted]}

    class Graph:
        def invoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> Any:
            return original

        async def ainvoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> Any:
            return original

    app = transport()
    app.register(Graph(), "approval", async_mode=async_mode)

    response = await invoke(app, {"input": {}}, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body()) == {
        "output": {
            "values" if key == "dataclass-list" else key: [
                {"value": {"answer": [False, 0]}, "id": "stable-id"}
            ]
        }
    }
