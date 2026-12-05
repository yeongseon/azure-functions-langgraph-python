"""Tests for contracts (request/response models)."""

from __future__ import annotations

from typing import Any, get_args

from langgraph.types import StreamMode
from pydantic import BaseModel, JsonValue, ValidationError
import pytest

from azure_functions_langgraph.contracts import (
    ErrorResponse,
    GraphInfo,
    HealthResponse,
    InvokeRequest,
    InvokeResponse,
    StateResponse,
    StreamRequest,
    build_invoke_request_model,
    build_stream_request_model,
)


@pytest.mark.parametrize("kind", ["invoke", "json", "stream"])
@pytest.mark.parametrize("typed", [False, True])
def test_runtime_context_is_forbidden_only_at_envelope_root(kind: str, typed: bool) -> None:
    class Input(BaseModel):
        context: str

    inner = Input if typed else None
    model = (
        build_stream_request_model(inner)
        if kind == "stream"
        else build_invoke_request_model(inner, native_json=kind == "json")
    )
    payload: dict[str, Any] = {"input": {"context": "ordinary-state"}, "unknown": 1}
    parsed = model.model_validate(payload)
    assert parsed.model_dump()["input"] == {"context": "ordinary-state"}
    assert "unknown" not in parsed.model_dump()
    client_values: list[Any] = [None, {}, "client-secret"]
    for context in client_values:
        with pytest.raises(ValidationError) as raised:
            model.model_validate({**payload, "context": context})
        assert [(e["loc"], e["type"]) for e in raised.value.errors()] == [
            (("context",), "extra_forbidden")
        ]
    schema = model.model_json_schema()
    assert schema["not"] == {"required": ["context"]}
    assert "context" not in schema["properties"]


class TestInvokeRequest:
    def test_minimal(self) -> None:
        req = InvokeRequest(input={"messages": [{"role": "human", "content": "hi"}]})
        assert req.input is not None
        assert req.input["messages"][0]["content"] == "hi"
        assert req.config is None

    def test_with_config(self) -> None:
        req = InvokeRequest(
            input={"messages": []},
            config={"configurable": {"thread_id": "t1"}},
        )
        assert req.config is not None
        assert req.config["configurable"]["thread_id"] == "t1"

    def test_command_roundtrips_with_null_input_default(self) -> None:
        request = InvokeRequest.model_validate(
            {"command": {"resume": False}, "config": {"configurable": {"thread_id": "t"}}}
        )

        decoded = InvokeRequest.model_validate_json(request.model_dump_json())

        assert decoded.command is not None
        assert decoded.command.resume is False

    @pytest.mark.parametrize("custom", [False, True])
    def test_schema_requires_one_input_form(self, custom: bool) -> None:
        class Input(BaseModel):
            message: str

        model = build_invoke_request_model(Input if custom else None)
        schema = model.model_json_schema()
        assert [branch["required"] for branch in schema["oneOf"]] == [
            ["input"],
            ["command", "config"],
        ]
        command_schema = schema["$defs"]["ResumeCommand"]
        assert command_schema["additionalProperties"] is False
        assert command_schema["required"] == ["resume"]
        assert command_schema["properties"]["resume"]["not"] == {"type": "null"}
        assert model.model_validate(
            {"command": {"resume": False}, "config": {"configurable": {"thread_id": "t"}}}
        ).model_dump()["command"] == {"resume": False}
        for invalid in ({}, {"input": None}, {"input": {}, "command": {"resume": True}}):
            with pytest.raises(ValidationError):
                model.model_validate(invalid)

    @pytest.mark.parametrize("custom", [False, True])
    def test_command_schema_rejects_missing_thread_configuration(self, custom: bool) -> None:
        class Input(BaseModel):
            message: str

        schema = build_invoke_request_model(Input if custom else None).model_json_schema()
        branch = schema["oneOf"][1]
        assert branch["required"] == ["command", "config"]
        config = branch["properties"]["config"]
        assert config["type"] == "object"
        assert config["required"] == ["configurable"]
        configurable = config["properties"]["configurable"]
        assert configurable["type"] == "object"
        assert configurable["required"] == ["thread_id"]
        assert configurable["properties"]["thread_id"] == {"type": "string", "minLength": 1}
        assert branch["properties"]["input"] == {"type": "null"}
        assert schema["oneOf"][0]["properties"]["command"] == {"type": "null"}


class TestStreamRequest:
    def test_defaults(self) -> None:
        req = StreamRequest(input={"messages": []})
        assert req.stream_mode == "values"
        assert req.config is None
        assert req.subgraphs is None

    def test_custom_stream_mode(self) -> None:
        req = StreamRequest(input={"messages": []}, stream_mode="updates")
        assert req.stream_mode == "updates"

    @pytest.mark.parametrize("custom", [False, True])
    def test_stream_options_schema_and_admission(self, custom: bool) -> None:
        # Given the generic or inner-model OpenAPI envelope.
        class Input(BaseModel):
            message: str

        model = build_stream_request_model(Input if custom else None)
        payload = {"input": {"message": "hi"}, "stream_mode": ["updates"], "subgraphs": False}
        # When parsing and generating schema, then list form and false survive.
        assert model.model_validate(payload).model_dump()["stream_mode"] == ["updates"]
        assert model.model_validate(payload).model_dump()["subgraphs"] is False
        options = model.model_json_schema()["properties"]["stream_mode"]["anyOf"]
        array = next(option for option in options if option["type"] == "array")
        assert array["minItems"] == 1
        assert array["items"]["enum"] == list(get_args(StreamMode))
        for bad in ([], ["not-a-mode"], ["updates", 7], [None], [["updates"]], None, True):
            with pytest.raises(ValidationError):
                model.model_validate({**payload, "stream_mode": bad})
        invalid_booleans: tuple[JsonValue, ...] = (0, 1, "true", [], {})
        for bad_bool in invalid_booleans:
            with pytest.raises(ValidationError):
                model.model_validate({**payload, "subgraphs": bad_bool})

    def test_malformed_list_has_bounded_validation_errors(self) -> None:
        with pytest.raises(ValidationError) as error:
            StreamRequest.model_validate({"input": {}, "stream_mode": [0] * 1000})
        assert error.value.error_count() == 1

    @pytest.mark.parametrize("custom", [False, True])
    @pytest.mark.parametrize("native_json", [False, True])
    def test_stream_inherits_invoke_envelope(self, custom: bool, native_json: bool) -> None:
        class Input(BaseModel):
            message: str

        model = build_stream_request_model(Input if custom else None, native_json=native_json)
        invoke = build_invoke_request_model(Input if custom else None, native_json=native_json)
        assert model.model_json_schema()["oneOf"] == invoke.model_json_schema()["oneOf"]
        config = {"configurable": {"thread_id": "t"}}
        payloads = [
            {},
            {"input": None},
            {"input": {"message": "hi"}},
            {"command": {"resume": False}, "config": config},
            {"command": {"resume": False}, "input": None, "config": config},
            {"input": {"message": "hi"}, "command": None},
        ]
        for payload in payloads:
            try:
                expected = invoke.model_validate(payload).model_dump(exclude_unset=True)
            except ValidationError:
                with pytest.raises(ValidationError):
                    model.model_validate(payload)
            else:
                assert model.model_validate(payload).model_dump(exclude_unset=True) == expected


class TestInvokeResponse:
    def test_output(self) -> None:
        resp = InvokeResponse(output={"result": "done"})
        assert resp.output["result"] == "done"

    def test_json_serializable(self) -> None:
        resp = InvokeResponse(output={"k": "v"})
        data = resp.model_dump_json()
        assert '"k"' in data


class TestGraphInfo:
    def test_defaults(self) -> None:
        info = GraphInfo(name="agent")
        assert info.name == "agent"
        assert info.description is None
        assert info.has_checkpointer is False

    def test_with_checkpointer(self) -> None:
        info = GraphInfo(name="agent", has_checkpointer=True)
        assert info.has_checkpointer is True


class TestHealthResponse:
    def test_defaults(self) -> None:
        resp = HealthResponse()
        assert resp.status == "ok"
        assert resp.graphs == []

    def test_with_graphs(self) -> None:
        resp = HealthResponse(graphs=[GraphInfo(name="a"), GraphInfo(name="b")])
        assert len(resp.graphs) == 2


class TestErrorResponse:
    def test_minimal(self) -> None:
        resp = ErrorResponse(error="bad")
        assert resp.error == "bad"
        assert resp.detail is None

    def test_with_detail(self) -> None:
        resp = ErrorResponse(error="bad", detail="more info")
        assert resp.detail == "more info"


class TestStateResponse:
    def test_minimal(self) -> None:
        resp = StateResponse(values={"messages": []})
        assert resp.values == {"messages": []}
        assert resp.next == []
        assert resp.metadata is None

    def test_with_all_fields(self) -> None:
        resp = StateResponse(
            values={"messages": [{"role": "assistant", "content": "hi"}]},
            next=["agent"],
            metadata={"step": 3},
        )
        assert resp.next == ["agent"]
        assert resp.metadata == {"step": 3}

    def test_json_serializable(self) -> None:
        resp = StateResponse(values={"k": "v"}, next=["node1"])
        data = resp.model_dump_json()
        assert '"k"' in data
        assert '"node1"' in data
