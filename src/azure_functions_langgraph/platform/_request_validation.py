from __future__ import annotations

from typing import TypeVar

import azure.functions as func
from pydantic import BaseModel, ValidationError

from azure_functions_langgraph._validation import sanitized_validation_errors
from azure_functions_langgraph.platform._common import (
    _check_unknown_platform_fields,
    _platform_error,
)

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_BodyT = TypeVar("_BodyT")


def _validate_platform_request(
    model_cls: type[_ModelT], body: _BodyT
) -> _ModelT | func.HttpResponse:
    """Apply unknown-field policy before parsing, preserving caller warning attribution."""
    unknown_error = _check_unknown_platform_fields(model_cls, body, stacklevel=3)
    if unknown_error is not None:
        return unknown_error
    try:
        return model_cls.model_validate(body)
    except ValidationError as exc:
        return _platform_error(422, sanitized_validation_errors(exc))
