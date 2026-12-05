"""Compare explicit HTTP resume commands with the unchanged official approval graph."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import dataclasses
from http.client import HTTPException
import importlib
from importlib.metadata import version
import json
from typing import TYPE_CHECKING

import azure.functions as func
from langgraph.types import Command
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._execution_plan import negotiate_version

from .interrupt_features import V3_UNSUPPORTED, native_blocker
from .interrupt_graph import load_graph, source_hash
from .interrupt_graph import stage as stage
from .interrupt_native import INITIAL, native_observations, payloads

if TYPE_CHECKING:
    from scripts.parity_report import Evidence, Observation, compare, fingerprint
else:
    from parity_report import Evidence, Observation, compare, fingerprint

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


def handler_transport() -> Transport:
    module, trace = load_graph()
    app = LangGraphApp(authorize=lambda context: context.thread_id != "stream-forbidden")
    app.register(graph=module.graph, name="parity")
    handlers = {
        function.get_function_name(): function.get_user_function()
        for function in app.function_app.get_functions()
    }

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation == "trace":
            return 200, json.dumps(
                {
                    **trace.entries,
                    "interrupt_ids": {
                        thread: [
                            item.id
                            for task in module.graph.get_state(
                                {"configurable": {"thread_id": thread}}
                            ).tasks
                            for item in task.interrupts
                        ]
                        for thread in ("approval-true", "approval-false", "stream-v1", "stream-v2")
                    },
                }
            )
        thread = str(payload.get("thread_id", ""))
        state = operation == "state"
        response = handlers[f"aflg_parity_{operation}"](
            func.HttpRequest(
                method="GET" if state else "POST",
                url=f"/{operation}",
                headers={"Content-Type": "application/json"},
                route_params={"thread_id": thread},
                body=b"" if state else json.dumps(payload).encode(),
            )
        )
        return response.status_code, response.get_body().decode()

    return call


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


def stream_parity(call: Transport, *, inspect_checkpoint: bool = True) -> dict[str, JsonValue]:
    from .streaming_updates import parse_sse

    graph = load_graph()[0].graph
    comparisons: dict[str, JsonValue] = {}
    for output_version in ("v1", "v2"):
        kwargs, error = negotiate_version(graph.stream, output_version, "parity")
        thread = f"stream-{output_version}"
        config = {"configurable": {"thread_id": thread}}
        options: dict[str, JsonValue] = {
            "config": config,
            "version": output_version,
            "stream_mode": "updates",
        }
        for decision in (True, False):
            label = f"{output_version}:{decision}"
            status, body = call("stream", {"input": deepcopy(INITIAL), **options})
            if error:
                comparisons[label] = status == 422
                continue
            direct = list(graph.stream(deepcopy(INITIAL), config, stream_mode="updates", **kwargs))
            saved = graph.get_state(config).tasks[0].interrupts[0]
            expected = json.loads(json.dumps(direct, default=lambda item: dataclasses.asdict(item)))
            events = parse_sse(body) if status == 200 else []
            interrupts = []
            for event in events:
                if isinstance(event, dict) and event["event"] == "data":
                    data = event["data"]
                    if isinstance(data, dict):
                        payload = data.get("data", data) if output_version == "v2" else data
                        if isinstance(payload, dict):
                            interrupts.extend(payload.get("__interrupt__", []))
            valid = len(interrupts) == 1 and isinstance(interrupts[0], dict)
            identity = interrupts[0].get("id") if valid else None
            comparisons[f"{label}:identity"] = isinstance(identity, str) and bool(identity)
            if inspect_checkpoint:
                trace_status, trace = call("trace", {})
                comparisons[f"{label}:checkpoint"] = trace_status == 200 and json.loads(trace).get(
                    "interrupt_ids", {}
                ).get(thread) == [identity]
            normalized = json.loads(json.dumps(events).replace(str(identity), saved.id))
            comparisons[f"{label}:pause"] = normalized == [
                *[{"event": "data", "data": part} for part in expected],
                {"event": "end", "data": {}},
            ]
            status, body = call(
                "stream", {"command": {"resume": {str(identity): decision}}, **options}
            )
            resumed = list(
                graph.stream(
                    Command(resume={saved.id: decision}), config, stream_mode="updates", **kwargs
                )
            )
            comparisons[f"{label}:resume"] = status == 200 and parse_sse(body) == [
                *[{"event": "data", "data": part} for part in json.loads(json.dumps(resumed))],
                {"event": "end", "data": {}},
            ]
    for key in ("update", "goto", "graph"):
        status, _ = call("stream", {"command": {"resume": False, key: {}}, **options})
        comparisons[f"reject:{key}"] = status == 422
    if inspect_checkpoint:
        status, _ = call(
            "stream",
            {
                "command": {"resume": False},
                "config": {"configurable": {"thread_id": "stream-forbidden"}},
            },
        )
        comparisons["unauthorized"] = status == 403
    return {"comparisons": comparisons, "outcome": "pass" if all(comparisons.values()) else "fail"}


def run(call: Transport | None = None) -> Evidence:
    blocker = native_blocker()
    native = [] if blocker else native_observations()
    hosted = [] if blocker else hosted_observations(call or handler_transport())
    comparisons = compare(native, hosted)
    native_fingerprint = fingerprint([o.model_dump(mode="json") for o in native])
    hosted_fingerprint = fingerprint([o.model_dump(mode="json") for o in hosted])
    matches = all(comparisons.values()) and native_fingerprint == hosted_fingerprint
    streams = stream_parity(call or handler_transport())
    diagnostics: dict[str, JsonValue] = {"streams": streams}
    matches = matches and streams["outcome"] == "pass"
    if blocker == V3_UNSUPPORTED and version("langgraph") == "1.0.0":
        diagnostic: dict[str, JsonValue] = {
            "driver": "invoke(Command(resume=...)); not v3 event parity"
        }
        try:
            legacy = native_observations(legacy_invoke=True)
            actual = hosted_observations(call or handler_transport())
            legacy_comparisons = compare(legacy, actual)
            legacy_fingerprint = fingerprint([o.model_dump(mode="json") for o in legacy])
            actual_fingerprint = fingerprint([o.model_dump(mode="json") for o in actual])
            diagnostic.update(
                outcome="pass"
                if all(legacy_comparisons.values()) and legacy_fingerprint == actual_fingerprint
                else "fail",
                comparisons=dict(legacy_comparisons),
                fingerprints={"native": legacy_fingerprint, "hosted": actual_fingerprint},
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RuntimeError,
            OSError,
            HTTPException,
        ) as error:
            diagnostic.update(
                outcome="fail", comparisons={"complete": False}, error=type(error).__name__
            )
        diagnostics["legacy_invoke"] = diagnostic
    return Evidence(
        case_id="interrupt-resume",
        level="local-host" if call else "registered-handler",
        outcome="blocked" if blocker else "pass" if matches else "fail",
        blocked_reason=blocker,
        diagnostics=diagnostics,
        comparisons=comparisons,
        fingerprints={"native": native_fingerprint, "hosted": hosted_fingerprint},
        environment=importlib.import_module("certify_parity").environment(),
        source_diff=(
            "Remove interactive driver from config assignment onward; attach node-entry "
            "callback only. Graph/schema/checkpointer unchanged."
        ),
        source_sha256=source_hash(),
        model="none; upstream has no model (no substitution)",
        checks={}
        if blocker
        else {
            "native_v3_driver": "initial.output consumed; resumed.output consumed",
            "native_wrong_thread_preserves_original": native[0].events[1],
            "native_resumed_node_entries": native[0].events[2],
            "hosted_resume_attempt": hosted[0].events[3],
            "hosted_negative_statuses": hosted[0].events[0],
            "structured_interrupt_parity": comparisons["0:output"],
            "v3_http_event_api": "unsupported; no native stream_events route",
            "checkpoint_history": (
                "native pending snapshot retained; native HTTP has no history route"
            ),
        },
        backend="InMemorySaver",
        inputs=payloads(),
        not_applicable=(
            "Azure: not covered: no authorization",
            "Exactly-once effects and Durable restart certification excluded",
        ),
    )
