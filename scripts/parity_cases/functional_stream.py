from __future__ import annotations

from collections.abc import Callable
from inspect import signature
import json
from types import ModuleType
from typing import TYPE_CHECKING

from pydantic import JsonValue

from .stream_frames import rejection_detail, stream_frames, unsupported_version

if TYPE_CHECKING:
    from scripts.parity_report import fingerprint
else:
    from parity_report import fingerprint


def compare_stream(
    call: Callable[[str, dict[str, JsonValue]], tuple[int, str]],
    workflow: Callable[[], ModuleType],
) -> dict[str, JsonValue]:
    graph = workflow().my_workflow
    comparisons: dict[str, JsonValue] = {}
    versions: dict[str, JsonValue] = {}
    for output_version in ("v1", "v2"):
        explicit_version = "version" in signature(graph.stream).parameters
        supported = explicit_version or output_version == "v1"
        hosted_checks: list[bool] = []
        kwargs = {"version": output_version} if explicit_version else {}
        config: dict[str, JsonValue] = {
            "configurable": {"thread_id": f"functional-stream-{output_version}"}
        }
        for label, value in (("scalar", 3), ("continuation", None)):
            payload: dict[str, JsonValue] = {
                "input": value,
                "config": config,
                "version": output_version,
                "stream_mode": "values",
            }
            status, body = call("stream", payload)
            key = f"{output_version}:{label}"
            if not supported:
                rejected = unsupported_version(status, body)
                comparisons[f"{key}:unsupported-version"] = rejected
                hosted_checks.append(rejected)
                continue
            direct = list(graph.stream(value, config, stream_mode="values", **kwargs))
            expected: list[JsonValue] = [
                {"event": "data", "data": part} for part in json.loads(json.dumps(direct))
            ]
            expected.append({"event": "end", "data": {}})
            completed = status == 200 and fingerprint(stream_frames(body)) == fingerprint(expected)
            comparisons[key] = completed
            hosted_checks.append(completed)
        versions[output_version] = {
            "upstream": "supported" if supported else "unsupported",
            "hosted": ("executed" if supported else "rejection-confirmed")
            if all(hosted_checks)
            else "failed",
        }
        invalid: dict[str, dict[str, JsonValue]] = {
            "missing": {},
            "both": {"input": None, "command": {"resume": False}, "config": config},
        }
        for label, payload in invalid.items():
            status, body = call("stream", {**payload, "version": output_version})
            expected_error: JsonValue = [
                {"loc": ["input"], "type": "missing"}
                if label == "missing"
                else {"loc": [], "type": "value_error"}
            ]
            comparisons[f"{output_version}:{label}"] = (
                status == 422 and rejection_detail(body) == expected_error
            )
    return {
        "comparisons": comparisons,
        "outcome": "pass" if all(comparisons.values()) else "fail",
        "versions": versions,
    }
