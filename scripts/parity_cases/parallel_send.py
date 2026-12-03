"""Standalone official Send parity; aggregate roster integration is deliberately deferred."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Final, Literal
from unittest.mock import patch

import azure.functions as func
from certify_upstream_examples import BASELINES, load_file
from langchain_core.tracers.context import tracing_v2_callback_var
from langsmith import tracing_context
from parity_cases.streaming_updates import parse_sse
from parity_report import Observation, Record, compare, fingerprint
from pydantic import JsonValue, TypeAdapter

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.protocols import LangGraphLike

SOURCE: Final = BASELINES / "parallel_send.txt"
SOURCE_SHA256: Final = "6496d5108891e5274963956dfe521ceb16f1be3eab733693e4617baa347063e9"
SOURCE_URL: Final = (
    "https://github.com/langchain-ai/docs/blob/"
    "e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/"
    "langgraph-graph-api-send-command-send-py.mdx"
)
SUBJECTS: Final = ["lions", "elephants", "penguins"]
JOKES: Final = [
    "Why don't lions like fast food? Because they can't catch it!",
    "Why don't elephants use computers? They're afraid of the mouse!",
    "Why don't penguins like talking to strangers at parties? "
    "Because they find it hard to break the ice.",
]
Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


class State(Record):
    topic: str
    jokes: list[str]
    subjects: list[str] | None = None
    best_selected_joke: str | None = None


class Frame(Record):
    event: Literal["data", "end", "error"]
    data: dict[str, JsonValue]


class ParallelEvidence(Record):
    case_id: Literal["parallel-send"] = "parallel-send"
    level: Literal["registered-handler"] = "registered-handler"
    outcome: Literal["pass", "fail"]
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]
    environment: dict[str, str]
    source_sha256: str = SOURCE_SHA256
    source_url: str = SOURCE_URL
    source_diff: str = "Python fence unchanged; same source loaded independently in both lanes"
    model: str = "none; original deterministic joke_map, no substitution"
    backend: str = "none; upstream compile() unchanged"
    not_applicable: tuple[str, ...] = (
        "checkpoint state/history: no upstream checkpointer; final execution state compared",
        "nested namespaces and interrupt/resume: absent from selected graph",
        "installed-wheel certifier/local-host/aggregate gate: deferred roster integration",
        "Azure: not covered; no authorization or cloud calls",
    )


def graph() -> LangGraphLike:
    """Verify the retained upstream fence before loading an independent compiled graph."""
    source = SOURCE.read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("parallel upstream fixture changed; reverify pinned source")
    with tempfile.TemporaryDirectory(prefix="parallel-baseline-") as temporary:
        path = Path(temporary) / "upstream.py"
        path.write_bytes(source)
        result: LangGraphLike = load_file(path, "_official_parallel_send").graph
    return result


def payload() -> dict[str, JsonValue]:
    return {"input": {"topic": "jokes"}, "config": {}}


def handler_transport() -> Transport:
    app = LangGraphApp()
    app.register(graph=graph(), name="parity")
    handlers = {
        function.get_function_name(): function.get_user_function()
        for function in app.function_app.get_functions()
    }

    def call(operation: str, request: dict[str, JsonValue]) -> tuple[int, str]:
        response = handlers[f"aflg_parity_{operation}"](
            func.HttpRequest(
                method="POST",
                url=f"/{operation}",
                headers={"Content-Type": "application/json"},
                body=json.dumps(request).encode(),
            )
        )
        return response.status_code, response.get_body().decode()

    return call


def canonical_state(value: JsonValue) -> JsonValue:
    """Only reducer contribution order is immaterial; multiplicity and all fields survive."""
    state = State.model_validate(value)
    return state.model_copy(update={"jokes": sorted(state.jokes)}).model_dump(
        mode="json", exclude_unset=True
    )


def expected_states() -> list[JsonValue]:
    initial: dict[str, JsonValue] = {"topic": "jokes", "jokes": []}
    topics: dict[str, JsonValue] = {**initial, "subjects": list(SUBJECTS)}
    jokes: list[JsonValue] = sorted(JOKES)
    reduced: dict[str, JsonValue] = {**topics, "jokes": jokes}
    return [initial, topics, reduced, {**reduced, "best_selected_joke": "penguins"}]


def causal_updates(updates: list[JsonValue]) -> bool:
    """Accept every sibling permutation, but require all three workers before the join."""
    return (
        len(updates) == 5
        and updates[0] == {"generate_topics": {"subjects": SUBJECTS}}
        and sorted(json.dumps(item, sort_keys=True) for item in updates[1:4])
        == sorted(
            json.dumps({"generate_joke": {"jokes": [joke]}}, sort_keys=True) for joke in JOKES
        )
        and updates[-1] == {"best_joke": {"best_selected_joke": "penguins"}}
    )


def native() -> Observation:
    output = canonical_state(graph().invoke({"topic": "jokes"}, {}))
    values = [
        canonical_state(value)
        for value in graph().stream({"topic": "jokes"}, {}, stream_mode="values")
    ]
    updates = list(graph().stream({"topic": "jokes"}, {}, stream_mode="updates"))
    observation = Observation(output=output, error=None, events=values)
    if (
        output != expected_states()[-1]
        or values != expected_states()
        or not causal_updates(updates)
    ):
        raise RuntimeError("native parallel output/reducer/causal fixture failed")
    return observation


def stream_data(call: Transport, mode: str) -> tuple[list[JsonValue], bool]:
    status, body = call("stream", {**payload(), "stream_mode": mode})
    frames = TypeAdapter(list[Frame]).validate_python(parse_sse(body))
    complete = (
        status == 200
        and body.startswith("event: ")
        and body.replace("\r\n", "\n").endswith("\n\n")
        and all(
            len(frame.split("\n")) == 2
            for frame in body.replace("\r\n", "\n").removesuffix("\n\n").split("\n\n")
        )
        and bool(frames)
        and frames[-1] == Frame(event="end", data={})
        and all(frame.event == "data" for frame in frames[:-1])
    )
    return [frame.data for frame in frames if frame.event == "data"], complete


def run(call: Transport | None = None) -> ParallelEvidence:
    """Compare real graph execution through native and registered HTTP handlers."""
    from certify_parity import environment

    tracing_token = tracing_v2_callback_var.set(None)
    try:
        with (
            patch.dict(
                os.environ,
                LANGSMITH_TRACING="false",
                LANGSMITH_TRACING_V2="false",
                LANGCHAIN_TRACING_V2="false",
                LANGCHAIN_TRACING="false",
                LANGCHAIN_HANDLER="false",
            ),
            tracing_context(enabled=False),
        ):
            baseline = native()
            transport = call or handler_transport()
            status, body = transport("invoke", payload())
            output = TypeAdapter(dict[str, JsonValue]).validate_json(body)
            values, values_complete = stream_data(transport, "values")
            updates, updates_complete = stream_data(transport, "updates")
    finally:
        tracing_v2_callback_var.reset(tracing_token)
    hosted = Observation(
        output=canonical_state(output.get("output")),
        error=None if status == 200 and set(output) == {"output"} else "invoke contract",
        events=[canonical_state(value) for value in values] or [None],
    )
    comparisons = {
        **compare([baseline], [hosted]),
        "hosted_causal_order": causal_updates(updates),
        "values_complete": values_complete,
        "updates_complete": updates_complete,
        "final_state": hosted.events[-1] == baseline.output,
    }
    return ParallelEvidence(
        outcome="pass" if all(comparisons.values()) else "fail",
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint(baseline.model_dump(mode="json")),
            "hosted": fingerprint(hosted.model_dump(mode="json")),
        },
        environment=environment(),
    )
