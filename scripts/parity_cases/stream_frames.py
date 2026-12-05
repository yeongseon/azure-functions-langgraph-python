"""Compare the adapter's two-line data/end frames, not general-purpose SSE."""

from __future__ import annotations

from typing import Final

from pydantic import JsonValue, RootModel, ValidationError

JSON: Final = RootModel[JsonValue]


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
