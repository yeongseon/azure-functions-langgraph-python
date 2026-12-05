"""Compare the adapter's two-line data/end frames, not general-purpose SSE."""

from __future__ import annotations

import json
from typing import Final

from pydantic import JsonValue, RootModel, ValidationError

JSON: Final = RootModel[JsonValue]


def parse_sse(body: str) -> list[JsonValue]:
    """Parse finite data/error/end evidence, discarding only error correlation IDs."""
    events: list[JsonValue] = []
    frames = body.replace("\r\n", "\n").split("\n\n")
    if frames[-1]:
        raise RuntimeError("unterminated SSE frame")
    for frame in frames[:-1]:
        event_line, data_line = frame.splitlines()
        if not data_line.startswith("data: "):
            raise RuntimeError("malformed SSE frame")
        name = event_line.removeprefix("event: ") if event_line.startswith("event: ") else "message"
        data = json.loads(data_line.removeprefix("data: "))
        if name == "error" and not isinstance(data.pop("request_id", None), str):
            raise RuntimeError("missing error correlation id")
        events.append({"event": name, "data": data})
    return events


def stream_frames(body: str) -> list[JsonValue]:
    if not body.endswith("\n\n"):
        return []
    events: list[JsonValue] = []
    for frame in body[:-2].split("\n\n"):
        lines = frame.split("\n")
        if (
            len(lines) != 2
            or lines[0] not in ("event: data", "event: end")
            or not lines[1].startswith("data: ")
        ):
            return []
        try:
            data = JSON.model_validate_json(lines[1].removeprefix("data: ")).root
        except ValidationError:
            return []
        events.append({"event": lines[0].removeprefix("event: "), "data": data})
    return events


def rejection_detail(body: str) -> JsonValue:
    try:
        response = RootModel[dict[str, JsonValue]].model_validate_json(body).root
    except ValidationError:
        return None
    return response.get("detail")


def unsupported_version(status: int, body: str) -> bool:
    detail = rejection_detail(body)
    return (
        status == 422
        and isinstance(detail, str)
        and detail.endswith("does not accept a 'version' argument (requires langgraph>=1.1)")
    )
