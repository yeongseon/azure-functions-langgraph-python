"""Execute isolated upstream capabilities before using version-dependent observations."""

from __future__ import annotations

from parity_cases.interrupt_graph import load_graph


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
        if "stream_events(version='v3') is only supported" not in str(error):
            raise
        return "blocked: compiled approval graph does not implement stream_events(version='v3')"
    if not stream.interrupts or stream.interrupts[0].value != {
        "question": "Approve this action?",
        "details": "capability probe",
    }:
        return "blocked: pinned v3 approval driver does not expose structured interrupt values"
    return None


def dict_output_blocker() -> str | None:
    module, _ = load_graph()
    graph = module.graph
    config = {"configurable": {"thread_id": "dict-output-probe"}}
    initial = graph.invoke({"action_details": "capability probe", "status": "pending"}, config)
    if not initial.get("__interrupt__"):
        return "blocked: approval invoke does not expose __interrupt__ in dictionary output"
    resumed = graph.invoke({"resume": True}, config)
    if "status" not in resumed:
        return (
            "blocked: LangGraph resume-shaped dictionary output omits status; "
            "pending status is available only through checkpoint state"
        )
    return None
