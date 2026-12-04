"""Original approval graph observations, independent of HTTP transport."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Final

from langgraph.types import Command
from pydantic import JsonValue

from .interrupt_graph import load_graph

if TYPE_CHECKING:
    from scripts.parity_report import Observation
else:
    from parity_report import Observation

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


def native_observations(*, legacy_invoke: bool = False) -> list[Observation]:
    results = []
    for decision in (True, False):
        module, trace = load_graph()
        graph = module.graph
        thread = "approval-true" if decision else "approval-false"
        config = {"configurable": {"thread_id": thread}}
        if legacy_invoke:
            output = graph.invoke(deepcopy(INITIAL), config)
            interrupts = output["__interrupt__"]
            invoke_values = {key: value for key, value in output.items() if key != "__interrupt__"}
        else:
            stream = graph.stream_events(deepcopy(INITIAL), config=config, version="v3")
            _ = stream.output
            interrupts = stream.interrupts
            invoke_values = graph.get_state(config).values
        pending = graph.get_state(config)
        initial = {
            "interrupts": [item.value for item in interrupts],
            "invoke_values": invoke_values,
            "values": pending.values,
            "next": list(pending.next),
            "thread": pending.config["configurable"]["thread_id"],
        }
        wrong_config = {"configurable": {"thread_id": thread + "-other"}}
        try:
            graph.invoke(Command(resume=decision), wrong_config)
        except KeyError as error:
            if error.args != ("action_details",):
                raise
        isolated = graph.get_state(config).values == INITIAL
        before = dict(trace.entries)
        if legacy_invoke:
            final = graph.invoke(Command(resume=decision), config)
        else:
            resumed = graph.stream_events(Command(resume=decision), config=config, version="v3")
            final = resumed.output
        snapshot = graph.get_state(config)
        identity_preserved = bool(interrupts) and all(
            item.id and item.id == saved.id
            for item, saved in zip(
                interrupts,
                (item for task in pending.tasks for item in task.interrupts),
                strict=True,
            )
        )
        if (
            initial["interrupts"] != [QUESTION]
            or initial["next"] != ["approval"]
            or pending.values != INITIAL
            or invoke_values != INITIAL
            or final != {**INITIAL, "status": "approved" if decision else "rejected"}
            or snapshot.values != final
            or snapshot.next
            or not identity_preserved
            or not isolated
            or trace.entries["approval"] - before.get("approval", 0) != 1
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
                    {"interrupt_identity_preserved": identity_preserved},
                ],
            )
        )
    return results
