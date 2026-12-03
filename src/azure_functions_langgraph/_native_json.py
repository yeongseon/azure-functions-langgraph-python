"""Opt-in JSON transport contracts for non-dictionary graph state."""

from __future__ import annotations

from typing import Annotated, Any, Self

from pydantic import (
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

from azure_functions_langgraph.contracts import InvokeRequest, LangGraphVersion, ResumeCommand


def native_invoke_schema(schema: dict[str, Any]) -> None:
    """Describe key presence, not truthiness, including explicit null input."""
    input_schema = schema["properties"]["input"]
    if "$ref" in input_schema or "allOf" in input_schema:
        schema["properties"]["input"] = {"anyOf": [input_schema, {"type": "null"}]}
    schema["oneOf"] = [
        {"required": ["input"], "not": {"required": ["command"]}},
        {
            "required": ["command", "config"],
            "not": {"required": ["input"]},
            "properties": {
                "command": schema["properties"]["command"]["anyOf"][0],
                "config": {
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
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                message = "JSON object keys must be strings"
                raise ValueError(message)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif item is not None and not isinstance(item, (str, bool, int, float)):
            message = "Input must be a JSON value"
            raise ValueError(message)
    return value


class NativeJsonInvokeRequest(BaseModel):
    """Invoke JSON including null; serialize with exclude_unset to preserve key presence."""

    model_config = ConfigDict(frozen=True, json_schema_extra=native_invoke_schema)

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


class NativeJsonInvokeResponse(BaseModel):
    """Unwrapped JSON output for an opted-in graph."""

    output: JsonValue


class NativeJsonStateResponse(BaseModel):
    """Thread snapshot with its original JSON state value."""

    values: Any
    next: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] | None = None
