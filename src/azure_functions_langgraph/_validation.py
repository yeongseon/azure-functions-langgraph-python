"""Transport-agnostic input validation utilities.

All validators are pure functions that return an error message string on
failure or ``None`` on success.  Route layers (native and platform) are
responsible for converting error messages into their own HTTP response
format (``ErrorResponse`` vs ``_platform_error``).

.. versionadded:: 0.3.0
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import re
from typing import Any

from pydantic import ValidationError
from typing_extensions import TypedDict


class ValidationErrorDetail(TypedDict):
    """Payload-safe subset of a Pydantic validation error."""

    loc: list[str | int]
    type: str


def sanitized_validation_errors(
    exc: ValidationError, *, redact_command: bool = False
) -> list[ValidationErrorDetail]:
    """Return stable validation metadata without values, URLs, or context."""
    return [
        {
            "loc": ["body", "command"]
            if redact_command and error["loc"][:1] == ("command",)
            else list(error["loc"]),
            "type": error["type"],
        }
        for error in exc.errors(include_input=False, include_url=False, include_context=False)
    ]


def validate_input_messages(data: Any) -> list[ValidationErrorDetail] | None:
    """Reject ``input.messages`` entries that LangChain cannot coerce to messages.

    Applies the same coercion LangGraph's ``add_messages`` reducer performs, so
    a malformed client message fails as a client error before the graph runs
    instead of as a 500 inside it. Inputs without a ``messages`` key are not
    inspected. Details carry only the location and a fixed type, never the
    offending value.
    """
    if not isinstance(data, dict) or "messages" not in data:
        return None
    from langchain_core.messages import convert_to_messages

    messages = data["messages"]
    for index, item in enumerate(messages if isinstance(messages, list) else [messages]):
        try:
            convert_to_messages([item])
        except Exception:
            loc: list[str | int] = ["body", "input", "messages"]
            if isinstance(messages, list):
                loc.append(index)
            return [{"loc": loc, "type": "invalid_message"}]
    return None


def validate_resume_structure(body: Any, *, max_depth: int, max_nodes: int) -> str | None:
    """Bound untrusted resume data before Pydantic's recursive JsonValue validation."""
    if isinstance(body, dict) and isinstance(body.get("command"), dict):
        return validate_input_structure(
            body["command"].get("resume"), max_depth=max_depth, max_nodes=max_nodes
        )
    return None


# ---------------------------------------------------------------------------
# Graph-name / assistant-id validation
# ---------------------------------------------------------------------------

#: Pattern for valid graph names: starts with letter, then letters/digits/
#: underscores/hyphens, 1–64 characters total.
_GRAPH_NAME_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}")


def validate_graph_name(name: str) -> str | None:
    """Validate a graph registration name or assistant_id.

    Returns an error message if invalid, ``None`` if valid.
    """
    if not name:
        return "Graph name must not be empty"
    if not _GRAPH_NAME_RE.fullmatch(name):
        return (
            f"Invalid graph name {name!r}. "
            "Must start with a letter, contain only letters, digits, "
            "underscores or hyphens, and be 1–64 characters."
        )
    return None


# ---------------------------------------------------------------------------
# Thread-id validation
# ---------------------------------------------------------------------------

#: Maximum allowed thread_id length.
_MAX_THREAD_ID_LENGTH = 256

#: Pattern for printable ASCII (space through tilde) — excludes control chars.
_PRINTABLE_RE = re.compile(r"[\x20-\x7e]+")


def validate_thread_id(thread_id: str) -> str | None:
    """Validate a thread_id string (permissive — non-empty printable, max length).

    Returns an error message if invalid, ``None`` if valid.
    """
    if not thread_id:
        return "Thread ID must not be empty"
    if len(thread_id) > _MAX_THREAD_ID_LENGTH:
        return f"Thread ID exceeds maximum length of {_MAX_THREAD_ID_LENGTH} characters"
    if not _PRINTABLE_RE.fullmatch(thread_id):
        return "Thread ID must contain only printable ASCII characters"
    return None


# ---------------------------------------------------------------------------
# Request body size validation
# ---------------------------------------------------------------------------


def validate_body_size(body: bytes, max_bytes: int) -> str | None:
    """Check that *body* does not exceed *max_bytes*.

    Returns an error message if too large, ``None`` if within limit.
    Must be called **before** JSON parsing to reject oversized payloads early.
    """
    if len(body) > max_bytes:
        return f"Request body too large: {len(body)} bytes (max {max_bytes} bytes)"
    return None


# ---------------------------------------------------------------------------
# Input / config depth and node-count validation
# ---------------------------------------------------------------------------


def _count_depth_and_nodes(
    data: Any,
    current_depth: int,
    max_depth: int,
    node_count: int,
    max_nodes: int,
) -> tuple[int, str | None]:
    """Recursively count depth and nodes.

    Returns ``(updated_node_count, error_message_or_none)``.
    """
    if current_depth > max_depth:
        return node_count, (f"Input exceeds maximum nesting depth of {max_depth}")
    if node_count > max_nodes:
        return node_count, (f"Input exceeds maximum node count of {max_nodes}")

    if isinstance(data, dict):
        for value in data.values():
            node_count += 1
            if node_count > max_nodes:
                return node_count, (f"Input exceeds maximum node count of {max_nodes}")
            node_count, err = _count_depth_and_nodes(
                value, current_depth + 1, max_depth, node_count, max_nodes
            )
            if err:
                return node_count, err
    elif isinstance(data, list):
        for item in data:
            node_count += 1
            if node_count > max_nodes:
                return node_count, (f"Input exceeds maximum node count of {max_nodes}")
            node_count, err = _count_depth_and_nodes(
                item, current_depth + 1, max_depth, node_count, max_nodes
            )
            if err:
                return node_count, err

    return node_count, None


def validate_input_structure(
    data: Any,
    *,
    max_depth: int = 32,
    max_nodes: int = 10_000,
) -> str | None:
    """Validate nesting depth and total node count of user-supplied data.

    Intended for the ``input`` and ``config``/``configurable`` fields —
    the only fields that can contain arbitrarily deep user data.

    Returns an error message if invalid, ``None`` if valid.
    """
    if not isinstance(data, (dict, list)):
        # Scalars are always fine
        return None
    _, err = _count_depth_and_nodes(data, 1, max_depth, 0, max_nodes)
    return err


def validate_native_config(
    config: Mapping[str, Any], allowed_configurable_keys: frozenset[str] = frozenset()
) -> str | None:
    """Apply the native client configuration policy without transport-specific errors.

    Shape/thread validation remains owned by the request parser. Internal names
    are forbidden even when mistakenly included in a registration allow-list.
    """
    if config.keys() - {"configurable"}:
        return "Only config.configurable is client configurable"
    configurable = config.get("configurable")
    if isinstance(configurable, Mapping):
        if any(not isinstance(key, str) for key in configurable):
            return "config.configurable keys must be strings"
        if any(key.startswith("__") for key in configurable):
            return "Internal configurable keys are not permitted"
        if configurable.keys() - ({"thread_id"} | allowed_configurable_keys):
            return "Unapproved config.configurable field"
    return None


def snapshot_allowed_configurable_keys(keys: Iterable[str]) -> frozenset[str]:
    """Freeze a registration's client-selectable ``configurable`` keys.

    A bare string is rejected: iterating it would silently allow single
    characters instead of the intended key name.
    """
    if isinstance(keys, (str, bytes)):
        raise TypeError(
            "allowed_configurable_keys must be a collection of key names, "
            f"not a single {type(keys).__name__}; wrap it, e.g. {{'locale'}}"
        )
    return frozenset(keys)


# ---------------------------------------------------------------------------
# Public surface
# ---------------------------------------------------------------------------

__all__ = [
    "validate_graph_name",
    "validate_thread_id",
    "validate_body_size",
    "validate_input_structure",
]
