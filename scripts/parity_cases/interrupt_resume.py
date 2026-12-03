"""Compare explicit HTTP resume commands with the unchanged official approval graph."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import importlib
import json
from pathlib import Path
import shutil
from typing import Final

import azure.functions as func
from langgraph.types import Command
from parity_cases.interrupt_features import dict_output_blocker, native_blocker
from parity_cases.interrupt_graph import DRIVER, SOURCE, load_graph, source_hash
from parity_report import Evidence, Observation, compare, fingerprint
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]
INITIAL: Final[dict[str, JsonValue]] = {"action_details": "Transfer $500", "status": "pending"}
QUESTION: Final = {"question": "Approve this action?", "details": "Transfer $500"}


def payloads() -> list[dict[str, JsonValue]]:
    requests: list[dict[str, JsonValue]] = []
    for decision in (True, False):
        thread = "approval-true" if decision else "approval-false"
        config: dict[str, JsonValue] = {"configurable": {"thread_id": thread}}
        requests.extend(
            [
                {"input": deepcopy(INITIAL), "config": config},
                {"command": {"resume": decision}, "config": config},
                {
                    "command": {"resume": decision},
                    "config": {"configurable": {"thread_id": thread + "-other"}},
                },
                {"config": config},
                {"input": None, "config": config},
                {"input": {"resume": "not-a-boolean"}, "config": config},
            ]
        )
    return requests


def handler_transport() -> Transport:
    module, trace = load_graph()
    app = LangGraphApp()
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
                        for thread in ("approval-true", "approval-false")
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


def native_observations() -> list[Observation]:
    results = []
    for decision in (True, False):
        module, trace = load_graph()
        graph = module.graph
        thread = "approval-true" if decision else "approval-false"
        config = {"configurable": {"thread_id": thread}}
        stream = graph.stream_events(deepcopy(INITIAL), config=config, version="v3")
        _ = stream.output
        pending = graph.get_state(config)
        initial = {
            "interrupts": [item.value for item in stream.interrupts],
            "invoke_values": pending.values,
            "values": pending.values,
            "next": list(pending.next),
            "thread": pending.config["configurable"]["thread_id"],
        }
        # A fresh interrupted graph isolates each successful decision from the initial probe.
        module, trace = load_graph()
        graph = module.graph
        graph.invoke(deepcopy(INITIAL), config)
        wrong_config = {"configurable": {"thread_id": thread + "-other"}}
        try:
            graph.invoke(Command(resume=decision), wrong_config)
        except KeyError:
            pass
        isolated = graph.get_state(config).values == INITIAL
        before = dict(trace.entries)
        resumed = graph.stream_events(Command(resume=decision), config=config, version="v3")
        final = resumed.output
        snapshot = graph.get_state(config)
        if (
            initial["interrupts"] != [QUESTION]
            or initial["next"] != ["approval"]
            or pending.values != INITIAL
            or final["status"] != ("approved" if decision else "rejected")
        ):
            raise RuntimeError("native interrupt fixture failed")
        results.append(
            Observation(
                output={
                    "initial": initial,
                    "final": final,
                    "saved_final": snapshot.values,
                    "next": list(snapshot.next),
                },
                error=None,
                events=[
                    {"negative_http_statuses": [422, 422, 200]},
                    {"isolated": isolated},
                    {"approval_entries": trace.entries["approval"] - before.get("approval", 0)},
                    {"pending_after_resume": snapshot.values == INITIAL},
                    {"wrong_thread_preserves_original": isolated},
                    {
                        "interrupt_identity_preserved": bool(stream.interrupts)
                        and all(
                            item.id and item.id == saved.id
                            for item, saved in zip(
                                stream.interrupts,
                                (item for task in pending.tasks for item in task.interrupts),
                                strict=True,
                            )
                        )
                    },
                ],
            )
        )
    return results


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
        _, body = call("state", {"thread_id": thread})
        pending = json.loads(body)
        call(
            "invoke",
            {
                "command": {"resume": decision},
                "config": {"configurable": {"thread_id": thread + "-other"}},
            },
        )
        _, isolated_body = call("state", {"thread_id": thread})
        _, before = call("trace", {})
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
        if not valid_interrupts:
            interrupted = []
        interrupt_ids = [item.get("id") for item in interrupted if isinstance(item, dict)]
        identity_preserved = (
            bool(interrupt_ids)
            and all(isinstance(identity, str) and bool(identity) for identity in interrupt_ids)
            and interrupt_ids == json.loads(before).get("interrupt_ids", {}).get(thread)
        )
        resume_status, body = call("invoke", {"command": {"resume": decision}, "config": config})
        resumed = json.loads(body)
        _, body = call("state", {"thread_id": thread})
        final = json.loads(body)
        _, after = call("trace", {})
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


def run(call: Transport | None = None) -> Evidence:
    blocker = native_blocker() or dict_output_blocker()
    native = [] if blocker else native_observations()
    hosted = [] if blocker else hosted_observations(call or handler_transport())
    comparisons = compare(native, hosted)
    return Evidence(
        case_id="interrupt-resume",
        level="local-host" if call else "registered-handler",
        outcome="blocked" if blocker else "pass" if all(comparisons.values()) else "fail",
        blocked_reason=blocker,
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint([o.model_dump(mode="json") for o in native]),
            "hosted": fingerprint([o.model_dump(mode="json") for o in hosted]),
        },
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


def stage(app: Path) -> None:
    (app / "interrupt_graph.py").write_text(SOURCE.read_text().split(DRIVER)[0])
    shutil.copyfile(SOURCE.with_name("interrupt.LICENSE"), app / "interrupt.LICENSE")
    shutil.copyfile(Path(__file__).with_name("interrupt_graph.py"), app / "interrupt_trace.py")
    shutil.copyfile(
        SOURCE.parents[2] / "examples/official_langgraph_basic/host.json", app / "host.json"
    )
    (app / "function_app.py").write_text(
        "import json\nimport azure.functions as func\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "from interrupt_graph import graph\nfrom interrupt_trace import NodeTrace\n"
        "trace = NodeTrace()\nlanggraph_app = LangGraphApp()\n"
        "langgraph_app.register(graph=graph.with_config(callbacks=[trace]), "
        "name='official_interrupt')\n"
        "app = langgraph_app.function_app\n"
        "@app.route(route='parity-trace', auth_level=func.AuthLevel.FUNCTION)\n"
        "def parity_trace(req: func.HttpRequest) -> func.HttpResponse:\n"
        "    ids = {thread: [item.id for task in graph.get_state(\n"
        "        {'configurable': {'thread_id': thread}}).tasks for item in task.interrupts]\n"
        "        for thread in ('approval-true', 'approval-false')}\n"
        "    return func.HttpResponse(json.dumps({**trace.entries, 'interrupt_ids': ids}), "
        "mimetype='application/json')\n"
    )
