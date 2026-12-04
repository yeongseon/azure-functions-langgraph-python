"""Pydantic contracts and metadata dataclasses for request/response models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
from types import MappingProxyType
from typing import Any, Literal, Optional, Self, TypeGuard

from pydantic import (
    AliasChoices,
    AliasPath,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    ValidationInfo,
    create_model,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticUndefined

from azure_functions_langgraph._validation import ValidationErrorDetail

# LangGraph's ``invoke``/``stream`` (and their async twins) accept an optional
# ``version`` argument since LangGraph 1.1: ``"v2"`` returns the unified
# ``GraphOutput`` / ``StreamPart`` shapes, while ``"v1"`` preserves the legacy
# output. We expose this as an opt-in request field — the default (``None``)
# omits the argument entirely, so existing clients see no behaviour change.
LangGraphVersion = Literal["v1", "v2"]


def _field_input_names(model: type[BaseModel], name: str) -> tuple[str, ...]:
    alias = model.model_fields[name].validation_alias
    names: tuple[str, ...]
    if isinstance(alias, str):
        names = (alias,)
    elif isinstance(alias, AliasChoices):
        names = tuple(
            path[0]
            for path in alias.convert_to_aliases()
            if len(path) == 1 and isinstance(path[0], str)
        )
    elif isinstance(alias, AliasPath):
        names = tuple(part for part in alias.path if len(alias.path) == 1 and isinstance(part, str))
    else:
        names = ()
    return (*names, name)


def _invoke_schema(schema: dict[str, Any], model: type[BaseModel]) -> None:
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
    input_schema = properties[input_name].copy()
    input_schema.pop("default", None)
    if "anyOf" in input_schema:
        input_schema.update(input_schema.pop("anyOf")[0])
    command_schema = properties[command_name]["anyOf"][0]
    properties[input_name] = {"anyOf": [input_schema, {"type": "null"}]}
    schema["oneOf"] = [
        {
            "required": [input_name],
            "properties": {input_name: input_schema, command_name: {"type": "null"}},
        },
        {
            "required": [command_name, config_name],
            "properties": {
                **{name: {"type": "null"} for name in _field_input_names(model, "input")},
                input_name: {"type": "null"},
                command_name: command_schema,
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


class ResumeCommand(BaseModel):
    """Explicit interrupt answer; arbitrary non-null JSON preserves upstream semantics."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    resume: JsonValue = Field(json_schema_extra={"not": {"type": "null"}})

    @field_validator("resume")
    @classmethod
    def _require_resume(cls, value: JsonValue) -> JsonValue:
        if value is None:
            message = "resume must not be null"
            raise ValueError(message)
        json.dumps(value, allow_nan=False)
        return value


def _reject_client_context(data: Any) -> Any:
    if isinstance(data, dict) and "context" in data:
        raise ValidationError.from_exception_data(
            "ServerOwnedContext",
            [{"type": "extra_forbidden", "loc": ("context",), "input": None}],
        )
    return data


class InvokeRequest(BaseModel):
    """Request body for graph invocation."""

    model_config = ConfigDict(json_schema_extra=_invoke_schema)
    _server_context_only = model_validator(mode="before")(_reject_client_context)

    input: dict[str, Any] | None = Field(default=None, description="Input to the graph")
    command: ResumeCommand | None = None
    config: dict[str, Any] | None = Field(
        default=None,
        description="LangGraph config, e.g. {'configurable': {'thread_id': '...'}}",
    )
    version: LangGraphVersion | None = Field(
        default=None,
        description=(
            "Optional LangGraph output version ('v1' or 'v2'). Forwarded to "
            "graph.invoke(..., version=...) only when set; requires langgraph>=1.1. "
            "'v2' returns a GraphOutput {'value', 'interrupts'} shape."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _omit_null_alternative(cls, data: Any) -> Any:
        if isinstance(data, dict):
            input_key = next(
                (key for key in _field_input_names(cls, "input") if key in data), "input"
            )
            command_key = next(
                (key for key in _field_input_names(cls, "command") if key in data), "command"
            )
            input_alias = cls.model_fields["input"].validation_alias
            input_value = (
                input_alias.search_dict_for_path(data)
                if isinstance(input_alias, AliasPath)
                else data.get(input_key)
            )
            if isinstance(input_alias, AliasChoices):
                for choice in input_alias.choices:
                    path = AliasPath(choice) if isinstance(choice, str) else choice
                    value = path.search_dict_for_path(data)
                    if value is not PydanticUndefined:
                        input_value = value
                        break
            if input_value is not None and data.get(command_key) is None:
                return {key: value for key, value in data.items() if key != command_key}
            if data.get(command_key) is not None and data.get(input_key) is None:
                return {key: value for key, value in data.items() if key != input_key}
        return data

    @model_validator(mode="after")
    def _require_input_or_command(self, info: ValidationInfo) -> Self:
        supplied = self.model_fields_set & {"input", "command"}
        if self.input is None and self.command is not None:
            supplied.discard("input")
        if not supplied:
            raise ValidationError.from_exception_data(
                type(self).__name__, [{"type": "missing", "loc": ("input",), "input": None}]
            )
        if len(supplied) != 1 or ("command" in supplied and self.command is None):
            message = "Supply exactly one of input or command"
            raise ValueError(message)
        if self.command is None and self.input is None:
            raise ValidationError.from_exception_data(
                type(self).__name__, [{"type": "dict_type", "loc": ("input",), "input": None}]
            )
        if self.command is not None:
            configurable = (self.config or {}).get("configurable")
            if configurable is None or (
                isinstance(configurable, dict) and configurable.get("thread_id") is None
            ):
                message = "Resume requires config.configurable.thread_id"
                raise ValueError(message)
            if info.context is not None and info.context.get("has_checkpointer") is False:
                message = "Resume requires a checkpointer"
                raise ValueError(message)
        return self


class StreamRequest(BaseModel):
    """Request body for graph streaming."""

    model_config = ConfigDict(json_schema_extra={"not": {"required": ["context"]}})
    _server_context_only = model_validator(mode="before")(_reject_client_context)

    input: dict[str, Any] = Field(description="Input to the graph")
    config: dict[str, Any] | None = Field(
        default=None,
        description="LangGraph config, e.g. {'configurable': {'thread_id': '...'}}",
    )
    stream_mode: str = Field(
        default="values",
        description="Stream mode: 'values', 'updates', 'messages', or 'custom'",
    )
    version: LangGraphVersion | None = Field(
        default=None,
        description=(
            "Optional LangGraph output version ('v1' or 'v2'). Forwarded to "
            "graph.stream(..., version=...) only when set; requires langgraph>=1.1. "
            "'v2' emits unified StreamPart {'type','ns','data','interrupts'} events."
        ),
    )


class InvokeResponse(BaseModel):
    """Response body for graph invocation."""

    output: dict[str, Any] = Field(description="Graph output state")


# ------------------------------------------------------------------
# Transport-envelope model builders (issue #349)
#
# The native ``invoke``/``stream`` routes always speak the transport
# envelope on the wire: ``{"input": ..., "config": ...}`` in, ``{"output":
# ...}`` out (see ``_handlers.handle_invoke``). A user-supplied
# ``request_model``/``response_model`` describes the graph INPUT/OUTPUT
# payload — i.e. the *inner* schema — not the HTTP body. These builders wrap
# the caller's model inside the transport envelope so generated OpenAPI
# metadata matches the runtime contract instead of documenting the bare inner
# model. When no model is supplied, the generic ``dict``-typed envelope
# (``InvokeRequest``/``StreamRequest``/``InvokeResponse``) is used, which is
# still the honest wire contract.
# ------------------------------------------------------------------


def _is_model_type(model: object) -> TypeGuard[type[BaseModel]]:
    """Return ``True`` if *model* is a Pydantic ``BaseModel`` subclass."""
    return isinstance(model, type) and issubclass(model, BaseModel)


def build_invoke_request_model(
    input_model: type[Any] | None, *, native_json: bool = False
) -> type[BaseModel]:
    """Wrap a graph-input model in the ``invoke`` transport envelope.

    Returns an envelope accepting exactly one of ``input`` or ``command``.
    Falls back to the generic :class:`InvokeRequest` when *input_model* is not a
    Pydantic model. A request body is required even when its input model's fields
    are optional.
    """
    from azure_functions_langgraph._native_json import NativeJsonInvokeRequest

    base = NativeJsonInvokeRequest if native_json else InvokeRequest
    if _is_model_type(input_model):
        input_annotation: Any = input_model | None if native_json else input_model
        return create_model(
            f"InvokeRequest_{input_model.__name__}",
            __base__=base,
            input=(
                input_annotation,
                Field(default=None, description="Input to the graph"),
            ),
            config=(
                Optional[dict[str, Any]],  # noqa: UP045
                Field(
                    default=None,
                    description="LangGraph config, e.g. {'configurable': {'thread_id': '...'}}",
                ),
            ),
            version=(
                Optional[LangGraphVersion],  # noqa: UP045
                Field(
                    default=None,
                    description=(
                        "Optional LangGraph output version ('v1' or 'v2'); "
                        "forwarded to graph.invoke only when set (requires langgraph>=1.1)."
                    ),
                ),
            ),
        )
    return base


def build_invoke_response_model(
    output_model: type[Any] | None, *, native_json: bool = False
) -> type[BaseModel]:
    """Wrap a graph-output model in the ``invoke`` response envelope.

    Returns a model equivalent to ``{"output": <output_model>}``. Falls back to
    the generic :class:`InvokeResponse` when *output_model* is not a Pydantic
    model.
    """
    if _is_model_type(output_model):
        return create_model(
            f"InvokeResponse_{output_model.__name__}",
            output=(output_model, Field(description="Graph output state")),
        )
    if native_json:
        from azure_functions_langgraph._native_json import NativeJsonInvokeResponse

        return NativeJsonInvokeResponse
    return InvokeResponse


def build_stream_request_model(input_model: type[Any] | None) -> type[BaseModel]:
    """Wrap a graph-input model in the ``stream`` transport envelope.

    Returns a model equivalent to
    ``{"input": <input_model>, "config"?: ..., "stream_mode"?: ...}``. Falls back
    to the generic :class:`StreamRequest` when *input_model* is not a Pydantic
    model.
    """
    if _is_model_type(input_model):
        return create_model(
            f"StreamRequest_{input_model.__name__}",
            __base__=StreamRequest,
            input=(input_model, Field(description="Input to the graph")),
            config=(
                Optional[dict[str, Any]],  # noqa: UP045
                Field(
                    default=None,
                    description="LangGraph config, e.g. {'configurable': {'thread_id': '...'}}",
                ),
            ),
            stream_mode=(
                str,
                Field(
                    default="values",
                    description="Stream mode: 'values', 'updates', 'messages', or 'custom'",
                ),
            ),
            version=(
                Optional[LangGraphVersion],  # noqa: UP045
                Field(
                    default=None,
                    description=(
                        "Optional LangGraph output version ('v1' or 'v2'); "
                        "forwarded to graph.stream only when set (requires langgraph>=1.1)."
                    ),
                ),
            ),
        )
    return StreamRequest


class GraphInfo(BaseModel):
    """Information about a registered graph."""

    name: str
    description: str | None = None
    has_checkpointer: bool = False


class HealthStatus(BaseModel):
    """Minimal liveness response for the anonymous health probe.

    Intentionally free of any registered-graph inventory so an
    unauthenticated caller only learns "the process is up".
    """

    status: str = "ok"


class HealthResponse(BaseModel):
    """Detailed health response (protected ``/health/details`` surface)."""

    status: str = "ok"
    graphs: list[GraphInfo] = Field(default_factory=list)


class ReadinessResponse(BaseModel):
    status: Literal["ready", "unready"]
    components: dict[str, Literal["ok", "failed"]]


class ErrorResponse(BaseModel):
    """Error response body."""

    error: str
    detail: str | list[ValidationErrorDetail] | None = None
    request_id: str | None = None


class StateResponse(BaseModel):
    """Response body for thread state retrieval."""

    values: dict[str, Any] = Field(description="Current state values")
    next: list[str] = Field(default_factory=list, description="Next node(s) to execute")
    metadata: dict[str, Any] | None = Field(default=None, description="State metadata")


# ------------------------------------------------------------------
# Metadata dataclasses (stdlib only — no Pydantic dependency)
# ------------------------------------------------------------------


@dataclass(frozen=True)
class RouteMetadata:
    """Metadata for a single HTTP route."""

    path: str
    method: str
    summary: str = ""
    description: str = ""
    parameters: tuple[Mapping[str, Any], ...] = ()
    request_model: type[Any] | None = None
    response_model: type[Any] | None = None


@dataclass(frozen=True)
class RegisteredGraphMetadata:
    """Public metadata about a registered graph.

    Used by external consumers like ``azure-functions-openapi-python``.
    """

    name: str
    description: str | None = None
    routes: tuple[RouteMetadata, ...] = ()


@dataclass(frozen=True)
class AppMetadata:
    """Top-level metadata snapshot for all registered routes.

    All collections are read-only.  ``graphs`` is exposed as a
    :class:`~types.MappingProxyType` so consumers cannot mutate it.
    Nested parameter dicts inside :class:`RouteMetadata` are also
    wrapped in :class:`~types.MappingProxyType` for deep immutability.
    """

    graphs: Mapping[str, RegisteredGraphMetadata] = field(
        default_factory=lambda: MappingProxyType({})
    )
    app_routes: tuple[RouteMetadata, ...] = ()
