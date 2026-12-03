"""Canonicalize generated message identities across independent example runs only."""

from __future__ import annotations

import re

from pydantic import JsonValue


def normalize_message_ids(value: JsonValue) -> JsonValue:
    """Keep missing/explicit ids distinct; ignore only canonical auto ids in messages."""
    if isinstance(value, list):
        return [normalize_message_ids(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: normalize_message_ids(item) for key, item in value.items()}
    messages = result.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            data = message.get("data") if set(message) == {"type", "data"} else message
            if (
                isinstance(data, dict)
                and isinstance(data.get("type"), str)
                and data.get("type") in {"ai", "human", "system", "tool", "function", "chat"}
                and message.get("type") == data.get("type")
                and "content" in data
                and isinstance(identifier := data.get("id"), str)
                and re.fullmatch(
                    r"lc_[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                    identifier,
                )
            ):
                data["id"] = "lc_00000000-0000-4000-8000-000000000000"
    return result
