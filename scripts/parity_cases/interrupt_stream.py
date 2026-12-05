"""Stream evidence for the pinned approval graph; never substitutes for its v3 driver."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict
from http.client import HTTPException
from inspect import signature
import json
from typing import TYPE_CHECKING, Literal

from langgraph.types import Command
from pydantic import JsonValue

from .interrupt_graph import load_graph
from .interrupt_native import INITIAL
from .stream_frames import rejection_detail, stream_frames, unsupported_version

if TYPE_CHECKING:
    from scripts.parity_report import fingerprint
else:
    from parity_report import fingerprint

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


def checkpoint_matches(call: Transport, thread: str, ids: list[str]) -> bool:
    status, body = call("trace", {})
    try:
        trace = json.loads(body)
    except json.JSONDecodeError:
        return False
    return (
        status == 200
        and isinstance(trace, dict)
        and isinstance(trace.get("interrupt_ids"), dict)
        and trace["interrupt_ids"].get(thread) == ids
    )


def state_matches(call: Transport, thread: str, expected: dict[str, JsonValue]) -> bool:
    try:
        status, body = call("state", {"thread_id": thread})
        state = json.loads(body)
    except (json.JSONDecodeError, HTTPException, OSError):
        return False
    return (
        status == 200
        and isinstance(state, dict)
        and expected.keys() <= state.keys()
        and fingerprint({key: state[key] for key in expected}) == fingerprint(expected)
    )


def stream_parity(call: Transport, *, inspect_checkpoint: bool = True) -> dict[str, JsonValue]:
    graph = load_graph()[0].graph
    comparisons: dict[str, JsonValue] = {}
    versions: dict[str, JsonValue] = {}
    for output_version in ("v1", "v2"):
        explicit_version = "version" in signature(graph.stream).parameters
        supported = explicit_version or output_version == "v1"
        kwargs = {"version": output_version} if explicit_version else {}
        hosted_checks: list[bool] = []
        thread = f"stream-{output_version}"
        config: dict[str, JsonValue] = {"configurable": {"thread_id": thread}}
        options: dict[str, JsonValue] = {
            "config": config,
            "version": output_version,
            "stream_mode": "updates",
        }
        for decision in (True, False, 0):
            label = f"{output_version}:{decision}"
            status, body = call("stream", {"input": deepcopy(INITIAL), **options})
            if not supported:
                rejected = unsupported_version(status, body)
                comparisons[f"{label}:unsupported-version"] = rejected
                hosted_checks.append(rejected)
                continue
            direct = list(graph.stream(deepcopy(INITIAL), config, stream_mode="updates", **kwargs))
            pending = graph.get_state(config)
            saved = pending.tasks[0].interrupts[0]
            expected = json.loads(json.dumps(direct, default=asdict))
            events = stream_frames(body) if status == 200 else []
            interrupts = []
            for event in events:
                if isinstance(event, dict) and event["event"] == "data":
                    data = event["data"]
                    if isinstance(data, dict):
                        payload = data.get("data") if output_version == "v2" else data
                        if isinstance(payload, dict):
                            items = payload.get("__interrupt__", [])
                            if isinstance(items, list):
                                interrupts.extend(items)
            valid = (
                len(interrupts) == 1
                and isinstance(interrupts[0], dict)
                and isinstance(interrupts[0].get("id"), str)
                and bool(interrupts[0]["id"])
            )
            identity = interrupts[0]["id"] if valid else ""
            comparisons[f"{label}:identity"] = valid
            if inspect_checkpoint:
                comparisons[f"{label}:checkpoint"] = checkpoint_matches(call, thread, [identity])
                comparisons[f"{label}:pending"] = state_matches(
                    call, thread, {"values": pending.values, "next": list(pending.next)}
                )
            if valid:
                interrupts[0]["id"] = saved.id
            paused = status == 200 and fingerprint(events) == fingerprint(
                [
                    *[{"event": "data", "data": part} for part in expected],
                    {"event": "end", "data": {}},
                ]
            )
            comparisons[f"{label}:pause"] = paused
            hosted_checks.append(paused)
            if output_version == "v1" and decision is True:
                invalid: dict[str, dict[str, JsonValue]] = {
                    "missing": {},
                    "empty-command": {"command": {}},
                    "null-resume": {"command": {"resume": None}},
                    **{
                        key: {"command": {"resume": False, key: {}}}
                        for key in ("update", "goto", "graph")
                    },
                }
                for name, envelope in invalid.items():
                    rejected, detail = call("stream", {**options, **envelope})
                    expected_error: JsonValue = [
                        {
                            "loc": ["input"] if name == "missing" else ["body", "command"],
                            "type": "missing"
                            if name in ("missing", "empty-command")
                            else "value_error"
                            if name == "null-resume"
                            else "extra_forbidden",
                        }
                    ]
                    comparisons[f"reject:{name}"] = (
                        rejected == 422 and rejection_detail(detail) == expected_error
                    )
                if inspect_checkpoint:
                    comparisons["rejection_preserves_pending_fields"] = checkpoint_matches(
                        call, thread, [identity]
                    ) and state_matches(
                        call, thread, {"values": pending.values, "next": list(pending.next)}
                    )
            status, body = call("stream", {"command": {"resume": {identity: decision}}, **options})
            resumed = list(
                graph.stream(
                    Command(resume={saved.id: decision}), config, stream_mode="updates", **kwargs
                )
            )
            actual = stream_frames(body) if status == 200 else []
            completed = status == 200 and fingerprint(actual) == fingerprint(
                [
                    *[{"event": "data", "data": part} for part in json.loads(json.dumps(resumed))],
                    {"event": "end", "data": {}},
                ]
            )
            comparisons[f"{label}:resume"] = completed
            hosted_checks.append(completed)
            if inspect_checkpoint:
                final = graph.get_state(config)
                comparisons[f"{label}:final"] = state_matches(
                    call, thread, {"values": final.values, "next": list(final.next)}
                ) and checkpoint_matches(call, thread, [])
        versions[output_version] = {
            "upstream": "supported" if supported else "unsupported",
            "hosted": ("executed" if supported else "rejection-confirmed")
            if all(hosted_checks)
            else "failed",
        }
    if inspect_checkpoint:
        status, _ = call(
            "stream",
            {
                "command": {"resume": False},
                "config": {"configurable": {"thread_id": "stream-forbidden"}},
                "version": "v1",
            },
        )
        comparisons["unauthorized"] = status == 403
    outcome: Literal["pass", "fail"] = "pass" if all(comparisons.values()) else "fail"
    return {
        "comparisons": comparisons,
        "outcome": outcome,
        "versions": versions,
        "checkpoint_inspection": inspect_checkpoint,
    }
