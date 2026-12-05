"""Compare explicit HTTP resume commands with the unchanged official approval graph."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from http.client import HTTPException
import importlib
import json
import os
from typing import TYPE_CHECKING, Literal

from pydantic import JsonValue

from .interrupt_features import V3_UNSUPPORTED as V3_UNSUPPORTED
from .interrupt_features import native_blocker
from .interrupt_graph import handler_transport as handler_transport
from .interrupt_graph import load_graph as load_graph
from .interrupt_graph import source_hash
from .interrupt_graph import stage as stage
from .interrupt_native import INITIAL, native_observations, payloads
from .interrupt_stream import stream_parity as stream_parity

if TYPE_CHECKING:
    from scripts.parity_report import Evidence, Observation, compare, fingerprint
else:
    from parity_report import Evidence, Observation, compare, fingerprint

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]
INVOKE_DRIVER = "invoke(Command(resume=...))"
V3_DRIVER = "stream_events(version='v3'); initial.output consumed; resumed.output consumed"
TRANSPORT_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, HTTPException)


def hosted_observations(call: Transport) -> list[Observation]:
    results = []
    for decision in (True, False):
        thread = "approval-true" if decision else "approval-false"
        config: dict[str, JsonValue] = {"configurable": {"thread_id": thread}}
        initial_status, body = call("invoke", {"input": deepcopy(INITIAL), "config": config})
        try:
            initial_response = json.loads(body)
        except json.JSONDecodeError:
            initial_response = None
        initial_output = (
            initial_response.get("output") if isinstance(initial_response, dict) else None
        )
        pending_status, body = call("state", {"thread_id": thread})
        pending = json.loads(body)
        call(
            "invoke",
            {
                "command": {"resume": decision},
                "config": {"configurable": {"thread_id": thread + "-other"}},
            },
        )
        isolated_status, isolated_body = call("state", {"thread_id": thread})
        before_status, before = call("trace", {})
        interrupted = (
            initial_output.get("__interrupt__") if isinstance(initial_output, dict) else None
        )
        valid_interrupts = (
            isinstance(interrupted, list)
            and bool(interrupted)
            and all(
                isinstance(item, dict)
                and "value" in item
                and isinstance(item.get("id"), str)
                and bool(item["id"])
                for item in interrupted
            )
        )
        interrupted = interrupted if isinstance(interrupted, list) and valid_interrupts else []
        interrupt_ids = [item.get("id") for item in interrupted if isinstance(item, dict)]
        identity_preserved = (
            bool(interrupt_ids)
            and all(isinstance(identity, str) and bool(identity) for identity in interrupt_ids)
            and interrupt_ids == json.loads(before).get("interrupt_ids", {}).get(thread)
        )
        resume_status, body = call("invoke", {"command": {"resume": decision}, "config": config})
        resumed = json.loads(body)
        final_status, body = call("state", {"thread_id": thread})
        final = json.loads(body)
        after_status, after = call("trace", {})
        negatives = []
        invalid_inputs: list[dict[str, JsonValue]] = [
            {},
            {"input": None},
            {"input": {"resume": "not-a-boolean"}},
        ]
        for extra in invalid_inputs:
            status, _ = call("invoke", {**extra, "config": config})
            negatives.append(status)
        results.append(
            Observation(
                output={
                    "initial": {
                        "interrupts": [item["value"] for item in interrupted],
                        "invoke_values": {
                            key: value
                            for key, value in initial_output.items()
                            if key != "__interrupt__"
                        }
                        if isinstance(initial_output, dict)
                        else None,
                        "values": pending.get("values"),
                        "next": pending.get("next"),
                        "thread": thread,
                    },
                    "final": resumed.get("output"),
                    "saved_final": final.get("values"),
                    "next": final.get("next"),
                },
                error=(
                    f"Initial HTTP {initial_status}"
                    if initial_status != 200
                    else "Malformed initial interrupts"
                    if not valid_interrupts
                    else f"HTTP {resume_status}"
                    if resume_status != 200
                    else "State or trace HTTP failure"
                    if any(
                        status != 200
                        for status in (
                            pending_status,
                            isolated_status,
                            before_status,
                            final_status,
                            after_status,
                        )
                    )
                    else None
                ),
                events=[
                    {"negative_http_statuses": negatives},
                    {"isolated": json.loads(isolated_body).get("values") == INITIAL},
                    {
                        "approval_entries": json.loads(after).get("approval", 0)
                        - json.loads(before).get("approval", 0)
                    },
                    {"pending_after_resume": final.get("values") == INITIAL},
                    {
                        "wrong_thread_preserves_original": json.loads(isolated_body).get("values")
                        == INITIAL
                    },
                    {"interrupt_identity_preserved": identity_preserved},
                ],
            )
        )
    return results


@dataclass(frozen=True, slots=True)
class Result:
    outcome: Literal["pass", "fail", "blocked"]
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]
    diagnostics: dict[str, JsonValue] = field(default_factory=dict)
    checks: dict[str, JsonValue] = field(default_factory=dict)
    blocked_reason: str | None = None


def http_v3_events(call: Transport) -> dict[str, JsonValue]:
    """The adapter has no native HTTP v3 event contract; confirm it refuses the request."""
    status, _ = call(
        "stream",
        {
            "input": deepcopy(INITIAL),
            "config": {"configurable": {"thread_id": "http-v3-probe"}},
            "version": "v3",
            "stream_mode": "updates",
        },
    )
    return {
        "status": "unsupported",
        "contract": "no native HTTP v3 event contract; not verified, not substituted",
        "rejected": status == 422,
    }


def compared(native: list[Observation], hosted: list[Observation]) -> Result:
    comparisons = compare(native, hosted)
    native_fingerprint = fingerprint([o.model_dump(mode="json") for o in native])
    hosted_fingerprint = fingerprint([o.model_dump(mode="json") for o in hosted])
    return Result(
        outcome="pass"
        if all(comparisons.values()) and native_fingerprint == hosted_fingerprint
        else "fail",
        comparisons=comparisons,
        fingerprints={"native": native_fingerprint, "hosted": hosted_fingerprint},
        checks={
            "native_wrong_thread_preserves_original": native[0].events[1],
            "native_resumed_node_entries": native[0].events[2],
            "hosted_resume_attempt": hosted[0].events[3],
            "hosted_negative_statuses": hosted[0].events[0],
            "structured_interrupt_parity": comparisons["0:output"],
            "checkpoint_history": (
                "native pending snapshot retained; native HTTP has no history route"
            ),
        }
        if native and hosted
        else {},
    )


def evidence(
    case_id: Literal["interrupt-resume", "interrupt-v3-events"],
    call: Transport | None,
    result: Result,
) -> Evidence:
    return Evidence(
        case_id=case_id,
        level="local-host" if call else "registered-handler",
        outcome=result.outcome,
        blocked_reason=result.blocked_reason,
        diagnostics=result.diagnostics,
        comparisons=result.comparisons,
        fingerprints=result.fingerprints,
        environment={
            **importlib.import_module("certify_parity").environment(),
            "artifact_lane": os.environ.get("AFLG_PARITY_LANE", "candidate"),
        },
        source_diff=(
            "Remove interactive driver from config assignment onward; attach node-entry "
            "callback only. Graph/schema/checkpointer unchanged."
        ),
        source_sha256=source_hash(),
        model="none; upstream has no model (no substitution)",
        checks=result.checks,
        backend="InMemorySaver",
        inputs=payloads(),
        not_applicable=(
            "Azure: not covered: no authorization",
            "Exactly-once effects and Durable restart certification excluded",
        ),
    )


def run(call: Transport | None = None) -> Evidence:
    """Basic invoke plus Command(resume=...) contract; never needs v3 stream_events."""
    transport = call or handler_transport()
    native = native_observations()
    diagnostics: dict[str, JsonValue] = {}
    try:
        result = compared(native, hosted_observations(transport))
    except TRANSPORT_ERRORS as error:
        diagnostics["error"] = type(error).__name__
        empty = fingerprint([])
        result = Result(
            "fail", {"complete": False}, {"native": empty, "hosted": empty}, diagnostics
        )
    try:
        diagnostics["streams"] = stream_parity(transport)
    except (HTTPException, OSError, UnicodeDecodeError) as error:
        diagnostics["streams"] = {
            "outcome": "fail",
            "comparisons": {"complete": False},
            "error": type(error).__name__,
        }
    diagnostics["http_v3_events"] = http_v3_events(transport)
    checks = {**result.checks, "native_driver": INVOKE_DRIVER}
    return evidence(
        "interrupt-resume",
        call,
        Result(result.outcome, result.comparisons, result.fingerprints, diagnostics, checks),
    )


def run_v3(call: Transport | None = None) -> Evidence:
    """Upstream v3 event driver versus hosted result; blocked when v3 is unavailable."""
    transport = call or handler_transport()
    diagnostics: dict[str, JsonValue] = {"http_v3_events": http_v3_events(transport)}
    blocker = native_blocker()
    if blocker:
        empty = fingerprint([])
        result = Result(
            "blocked",
            {"complete": False},
            {"native": empty, "hosted": empty},
            diagnostics,
            blocked_reason=blocker,
        )
    else:
        try:
            compare_result = compared(
                native_observations(v3_events=True), hosted_observations(transport)
            )
        except TRANSPORT_ERRORS as error:
            diagnostics["error"] = type(error).__name__
            empty = fingerprint([])
            compare_result = Result("fail", {"complete": False}, {"native": empty, "hosted": empty})
        result = Result(
            compare_result.outcome,
            compare_result.comparisons,
            compare_result.fingerprints,
            diagnostics,
            {**compare_result.checks, "native_driver": V3_DRIVER},
        )
    return evidence("interrupt-v3-events", call, result)
