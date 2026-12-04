"""Opt-in JSON transport contracts for non-dictionary graph state."""

from __future__ import annotations

import math
from typing import Annotated, Any, Self

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    model_validator,
)

from azure_functions_langgraph.contracts import (
    InvokeRequest,
    LangGraphVersion,
    ResumeCommand,
    _field_input_names,
    _reject_client_context,
    _StreamOptions,
)


def native_invoke_schema(schema: dict[str, Any], model: type[BaseModel]) -> None:
    """Describe key presence, not truthiness, including explicit null input."""
    schema["not"] = {"required": ["context"]}
    properties = schema["properties"]
    names = {
        name: next(
            candidate
            for candidate in (*_field_input_names(model, name), field.serialization_alias)
            if isinstance(candidate, str) and candidate in properties
        )
        for name, field in model.model_fields.items()
        if name in {"input", "command", "config"}
    }
    input_name, command_name, config_name = (names[name] for name in ("input", "command", "config"))
    exclusions: dict[str, Any] = {}
    for field_name in ("input", "command"):
        aliases = (
            tuple(dict.fromkeys(_field_input_names(model, field_name)[:-1]))
            if isinstance(model.model_fields[field_name].validation_alias, AliasChoices)
            else ()
        )
        keys = aliases if names[field_name] in aliases else (names[field_name],)
        exclusions[field_name] = (
            {"anyOf": [{"required": [key]} for key in keys]}
            if len(keys) > 1
            else {"required": [keys[0]]}
        )
    input_schema = properties[input_name]
    if "$ref" in input_schema or "allOf" in input_schema:
        properties[input_name] = {"anyOf": [input_schema, {"type": "null"}]}
    elif "anyOf" in input_schema and model.model_fields["input"].annotation != JsonValue:
        for branch in input_schema["anyOf"]:
            if branch.get("type") != "null" and "description" in input_schema:
                branch["description"] = input_schema["description"]
    schema["oneOf"] = [
        {"required": [input_name], "not": exclusions["command"]},
        {
            "required": [command_name, config_name],
            "not": exclusions["input"],
            "properties": {
                command_name: properties[command_name]["anyOf"][0],
                config_name: {
                    "type": "object",
                    "required": ["configurable"],
                    "properties": {
                        "configurable": {
                            "type": "object",
                            "required": ["thread_id"],
                            "properties": {"thread_id": {"type": "string", "minLength": 1}},
                        }
                    },
                },
            },
        },
    ]


def _validate_json_input(value: Any, _handler: ValidatorFunctionWrapHandler) -> Any:
    pending = [(value, False)]
    ancestors: set[int] = set()
    while pending:
        item, leaving = pending.pop()
        if leaving:
            ancestors.remove(id(item))
            continue
        if isinstance(item, (dict, list)):
            if id(item) in ancestors:
                message = "Input must not contain circular references"
                raise ValueError(message)
            ancestors.add(id(item))
            pending.append((item, True))
        if isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                message = "JSON object keys must be strings"
                raise ValueError(message)
            pending.extend((child, False) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, False) for child in item)
        elif isinstance(item, float) and not math.isfinite(item):
            message = "Input numbers must be finite JSON values"
            raise ValueError(message)
        elif item is not None and not isinstance(item, (str, bool, int, float)):
            message = "Input must be a JSON value"
            raise ValueError(message)
    return value


class NativeJsonInvokeRequest(BaseModel):
    """Invoke JSON including null; serialize with exclude_unset to preserve key presence."""

    model_config = ConfigDict(frozen=True, json_schema_extra=native_invoke_schema)
    _server_context_only = model_validator(mode="before")(_reject_client_context)

    input: Annotated[JsonValue, WrapValidator(_validate_json_input)] = Field(
        default=None, description="JSON input, including null continuation"
    )
    command: ResumeCommand | None = None
    config: dict[str, Any] | None = None
    version: LangGraphVersion | None = None

    @model_validator(mode="after")
    def _require_input_or_command(self, info: ValidationInfo) -> Self:
        supplied = self.model_fields_set & {"input", "command"}
        if not supplied:
            raise ValidationError.from_exception_data(
                type(self).__name__, [{"type": "missing", "loc": ("input",), "input": None}]
            )
        if len(supplied) != 1 or ("command" in supplied and self.command is None):
            message = "Supply exactly one of input or command"
            raise ValueError(message)
        if self.command is not None:
            InvokeRequest.model_validate(
                {"command": self.command, "config": self.config}, context=info.context
            )
        return self


class NativeJsonStreamRequest(_StreamOptions, NativeJsonInvokeRequest):
    """Stream JSON input or resume with invoke's exact key-presence admission."""


class NativeJsonInvokeResponse(BaseModel):
    """Unwrapped JSON output for an opted-in graph."""

    output: JsonValue


class NativeJsonStateResponse(BaseModel):
    """Thread snapshot with its original JSON state value."""

    values: Any
    next: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] | None = None
