from __future__ import annotations

from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING

from pydantic import JsonValue
import pytest

if TYPE_CHECKING:
    from scripts.message_comparison import normalize_message_ids as normalize_message_ids
else:
    _SPEC = importlib.util.spec_from_file_location(
        "_message_comparison",
        Path(__file__).resolve().parents[1] / "scripts/message_comparison.py",
    )
    assert _SPEC is not None and _SPEC.loader is not None
    _MODULE = importlib.util.module_from_spec(_SPEC)
    sys.modules[_SPEC.name] = _MODULE
    _SPEC.loader.exec_module(_MODULE)
    normalize_message_ids = _MODULE.normalize_message_ids

AUTO_ID = "lc_01234567-89ab-4cde-8fab-0123456789ab"
OTHER_AUTO_ID = "lc_abcdef01-2345-4678-9abc-0123456789ab"


@pytest.mark.parametrize("wrapped", [False, True])
def test_independent_generated_message_ids_compare_equal_without_mutating_input(
    wrapped: bool,
) -> None:
    # Given two independently generated messages with otherwise identical fields.
    data: dict[str, JsonValue] = {"type": "ai", "content": "hello", "id": AUTO_ID}
    other = {**data, "id": OTHER_AUTO_ID}
    left: JsonValue = {"messages": [{"type": "ai", "data": data} if wrapped else data]}
    right: JsonValue = {"messages": [{"type": "ai", "data": other} if wrapped else other]}
    original = deepcopy(left)

    # When independent observations are canonicalized.
    normalized = normalize_message_ids(left)

    # Then only generated identity differs, and the original observation is untouched.
    assert normalized == normalize_message_ids(right)
    assert left == original


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"id": None},
        {"id": "provider-reply"},
        {"id": "<generated-message-id>"},
        {"id": "lc_run--01234567-89ab-4cde-8fab-0123456789ab"},
        {"id": "lc_01234567-89ab-1cde-8fab-0123456789ab"},
        {"id": "lc_not-a-uuid"},
        {"id": OTHER_AUTO_ID, "content": "changed"},
        {"id": OTHER_AUTO_ID, "type": "human"},
        {"id": OTHER_AUTO_ID, "type": []},
        {"id": OTHER_AUTO_ID, "type": {}},
        {"id": OTHER_AUTO_ID, "tool_calls": [{"id": "call-2"}]},
        {"id": OTHER_AUTO_ID, "tool_call_id": "call-2"},
    ],
)
def test_message_contract_changes_remain_visible(change: dict[str, JsonValue]) -> None:
    # Given a message and a changed identity, content, type or tool-call relationship.
    message: dict[str, JsonValue] = {
        "type": "ai",
        "content": "hello",
        "id": AUTO_ID,
        "tool_calls": [{"id": "call-1"}],
        "tool_call_id": "call-1",
    }
    changed = {key: value for key, value in message.items() if key != "id"} | change

    # When independent observations are compared.
    left = normalize_message_ids({"messages": [message]})
    right = normalize_message_ids({"messages": [changed]})

    # Then no meaningful message difference is hidden.
    assert left != right


@pytest.mark.parametrize(
    "value",
    [
        {"id": AUTO_ID},
        {"type": "ai", "content": "hello", "id": AUTO_ID},
        {"messages": [{"id": AUTO_ID}]},
        {
            "messages": [
                {"type": "human", "data": {"type": "ai", "content": "hello", "id": AUTO_ID}}
            ]
        },
        {"messages": [{"type": "ai", "content": "hello", "id": "provider-reply"}]},
    ],
)
def test_non_generated_message_identity_is_preserved(value: JsonValue) -> None:
    # Given state identifiers, malformed envelopes or explicit message identifiers.
    original = deepcopy(value)

    # When canonicalizing an observation.
    normalized = normalize_message_ids(value)

    # Then unrelated identifiers and structures are retained exactly.
    assert normalized == original
