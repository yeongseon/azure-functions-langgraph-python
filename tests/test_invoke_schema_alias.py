"""Public invoke subclasses retain Pydantic's schema alias behavior."""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, AliasPath, Field, JsonValue
import pytest

from azure_functions_langgraph.contracts import InvokeRequest


@pytest.mark.parametrize("by_alias", [False, True])
@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_input_alias_schema_uses_generated_property(
    by_alias: bool, mode: Literal["validation", "serialization"]
) -> None:
    # Given a supported subclass using an input alias.
    class AliasedRequest(InvokeRequest):
        input: dict[str, JsonValue] = Field(alias="payload")

    # When Pydantic generates either schema mode with or without aliases.
    schema = AliasedRequest.model_json_schema(by_alias=by_alias, mode=mode)

    # Then the exclusive input branch refers to the actual property, not a missing one.
    name = "payload" if by_alias else "input"
    assert schema["oneOf"][0]["required"] == [name]
    assert schema["oneOf"][0]["properties"][name]["type"] == "object"
    assert schema["oneOf"][1]["properties"][name] == {"type": "null"}


def test_alias_choices_schema_and_null_command_roundtrip() -> None:
    class AliasedRequest(InvokeRequest):
        input: dict[str, JsonValue] = Field(validation_alias=AliasChoices("payload", "data"))

    schema = AliasedRequest.model_json_schema()
    assert schema["oneOf"][0]["required"] == ["payload"]
    for name in ("payload", "data"):
        request = AliasedRequest.model_validate({name: {"answer": False}, "command": None})
        assert request.input == {"answer": False}
        assert schema["oneOf"][1]["properties"][name] == {"type": "null"}


def test_input_alias_accepts_null_command() -> None:
    class AliasedRequest(InvokeRequest):
        input: dict[str, JsonValue] = Field(alias="payload")

    request = AliasedRequest.model_validate({"payload": {}, "command": None})

    assert request.input == {}


def test_nested_input_alias_accepts_null_command() -> None:
    class AliasedRequest(InvokeRequest):
        input: dict[str, JsonValue] = Field(validation_alias=AliasPath("payload", "state"))

    request = AliasedRequest.model_validate(
        {"payload": {"state": {"answer": False}}, "command": None}
    )

    assert request.input == {"answer": False}
