"""Public invoke subclasses retain Pydantic's schema alias behavior."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, JsonValue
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
