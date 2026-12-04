"""Execute isolated upstream capabilities before using version-dependent observations."""

from __future__ import annotations

from typing import Final

from .interrupt_graph import load_graph

V3_UNSUPPORTED: Final = (
    "blocked: compiled approval graph does not implement stream_events(version='v3')"
)


def native_blocker() -> str | None:
    module, _ = load_graph()
    graph = module.graph
    stream_events = getattr(graph, "stream_events", None)
    if stream_events is None:
        return "blocked: pinned approval driver requires graph.stream_events(version='v3')"
    try:
        stream = stream_events(
            {"action_details": "capability probe", "status": "pending"},
            config={"configurable": {"thread_id": "capability-probe"}},
            version="v3",
        )
        _ = stream.output
    except NotImplementedError as error:
        if str(error) != (
            "stream_events(version='v3') is only supported on Runnable subclasses "
            "that implement the v3 streaming protocol "
            "(BaseChatModel, CompiledGraph). "
            f"Got: {type(graph).__name__}"
        ):
            raise
        return V3_UNSUPPORTED
    if not stream.interrupts or stream.interrupts[0].value != {
        "question": "Approve this action?",
        "details": "capability probe",
    }:
        return "blocked: pinned v3 approval driver does not expose structured interrupt values"
    return None
