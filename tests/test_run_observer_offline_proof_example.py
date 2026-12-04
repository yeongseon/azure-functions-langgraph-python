"""Offline proof that built-in run-observer telemetry carries no request payloads.

Exercise the real registered handler and mutation observers without a Functions
host, credentials, or network. This is an internal regression, not a separate
deployable application.
"""

from __future__ import annotations

import json
import logging
from typing import Any, TypedDict

import azure.functions as func
from langgraph.graph import END, START, StateGraph
import pytest

from azure_functions_langgraph import LangGraphApp, LoggingRunObserver
from azure_functions_langgraph.observability import RunContext, RunObserver, RunRejectedReason


class ChatState(TypedDict, total=False):
    user_text: str
    reply: str


FAIL_MARKER = "!fail"


def echo(state: ChatState) -> dict[str, Any]:
    text = state.get("user_text", "")
    if text.endswith(FAIL_MARKER):
        raise RuntimeError(f"echo node failed for message: {text}")
    return {"reply": f"echo: {text}"}


builder = StateGraph(ChatState)
builder.add_node("echo", echo)
builder.add_edge(START, "echo")
builder.add_edge("echo", END)

compiled_graph = builder.compile()


GRAPH_NAME = "run_observer_offline_proof"
OBSERVER_LOGGER = "run_observer_offline_proof.observer"

# A dummy user message that must never appear in observer output.
CANARY = "CANARY-user-message-7f3a9c"

REQUEST_ID_OK = "fake-request-success"
REQUEST_ID_FAILED = "fake-request-failure"
REQUEST_ID_REJECTED = "fake-request-rejected"
THREAD_ID = "fake-thread-1"


class _Capture(logging.Handler):
    """Collect every record (and its rendered text) the observer logger emits."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _request(body: bytes, request_id: str) -> func.HttpRequest:
    return func.HttpRequest(
        method="POST",
        url=f"/api/graphs/{GRAPH_NAME}/invoke",
        body=body,
        headers={"Content-Type": "application/json", "X-Request-ID": request_id},
        route_params={"name": GRAPH_NAME},
    )


def run_proof(observer: RunObserver | None = None) -> dict[str, Any]:
    """Run success / failure / rejected runs and return what the observer emitted.

    *observer* defaults to the built-in ``LoggingRunObserver``; tests pass a
    deliberately leaky one to prove the canary check can fail.
    """
    logger = logging.getLogger(OBSERVER_LOGGER)
    capture = _Capture()
    logger.addHandler(capture)
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        app = LangGraphApp(observer=observer or LoggingRunObserver(logger))
        app.register(graph=compiled_graph, name=GRAPH_NAME)
        # Bindings are not needed to call the registered handler in-process.
        app.function_app.functions_bindings = {}
        handler = next(
            fn.get_user_function()
            for fn in app.function_app.get_functions()
            if fn.get_function_name() == f"aflg_{GRAPH_NAME}_invoke"
        )

        def body(text: str) -> bytes:
            return json.dumps(
                {
                    "input": {"user_text": text},
                    "config": {"configurable": {"thread_id": THREAD_ID}},
                }
            ).encode()

        responses = {
            "success": handler(_request(body(CANARY), REQUEST_ID_OK)),
            "failure": handler(_request(body(CANARY + FAIL_MARKER), REQUEST_ID_FAILED)),
            # Malformed JSON that still embeds the canary: rejected before the graph runs.
            "rejected": handler(_request(CANARY.encode(), REQUEST_ID_REJECTED)),
        }
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate

    return {
        "responses": responses,
        "records": [r for r in capture.records if hasattr(r, "langgraph_run")],
        "all_records": capture.records,
    }


def _record_texts(record: logging.LogRecord) -> list[str]:
    """Every textual surface of one record, including exception and extra fields."""
    # A standard formatter renders the message *and* the traceback / stack.
    texts = [logging.Formatter("%(levelname)s %(name)s %(message)s").format(record)]
    texts.append(record.getMessage())
    texts.append(repr(record.args))
    if record.exc_info:
        exc_type, exc_value, _tb = record.exc_info
        texts.append(f"{exc_type!r} {exc_value!r} {exc_value}")
    texts.append(str(record.exc_text))
    texts.append(str(record.stack_info))
    # Every attribute, including arbitrary ``extra=`` fields (not only ``langgraph_run``).
    for key, value in sorted(record.__dict__.items()):
        texts.append(f"{key}={value!r}")
        texts.append(json.dumps(value, sort_keys=True, default=str))
    return texts


def render(result: dict[str, Any]) -> str:
    """Return everything the observer logger emitted, as text.

    Covers the formatted message with traceback, ``args``, ``exc_info`` /
    ``exc_text`` / ``stack_info`` and every attribute in ``record.__dict__``.
    """
    lines: list[str] = []
    for record in result["all_records"]:
        lines.extend(_record_texts(record))
    return "\n".join(lines)


def assert_payload_free(result: dict[str, Any]) -> None:
    """Raise ``AssertionError`` if the canary is missing from the app or present in observer output.

    Uses explicit ``raise`` rather than ``assert`` so the check also runs under ``python -O``.
    """
    output = render(result)
    # The canary really flowed through the app (it is echoed in the success response)...
    if CANARY not in result["responses"]["success"].get_body().decode():
        raise AssertionError("canary did not reach the app; the proof would be vacuous")
    # ...yet none of the observer's output contains it.
    if CANARY in output:
        raise AssertionError("payload leaked into observer output")


def test_lifecycle_events_carry_safe_correlation_fields() -> None:
    result = run_proof()
    fields = [r.langgraph_run for r in result["records"]]

    assert [(f["run_id"], f["status"]) for f in fields] == [
        (REQUEST_ID_OK, "started"),
        (REQUEST_ID_OK, "completed"),
        (REQUEST_ID_FAILED, "started"),
        (REQUEST_ID_FAILED, "failed"),
        (REQUEST_ID_REJECTED, "rejected"),
    ]
    for f in fields:
        assert f["graph_name"] == GRAPH_NAME
        assert f["endpoint"] == "invoke"
    assert fields[1]["thread_id"] == THREAD_ID
    assert fields[3]["error_type"] == "RuntimeError"
    assert fields[4]["reason"] == "invalid_request"
    assert fields[4]["thread_id"] is None
    assert result["responses"]["success"].headers["X-Request-ID"] == REQUEST_ID_OK


def test_canary_flows_through_app_but_not_observer_output() -> None:
    result = run_proof()

    # Non-vacuous: the canary really reached the graph and came back in the response.
    assert CANARY in result["responses"]["success"].get_body().decode()
    # The failing node's exception message embeds the canary, yet only its class name is logged.
    assert result["responses"]["failure"].status_code >= 500
    output = render(result)
    assert CANARY not in output
    assert "echo node failed" not in output
    for record in result["all_records"]:
        assert CANARY not in repr(record.__dict__)
    assert_payload_free(result)


class _LeakyObserver:
    """Mutation: an observer that (wrongly) logs the exception message."""

    def __init__(self) -> None:
        self._log = logging.getLogger(OBSERVER_LOGGER)

    def on_run_started(self, ctx: RunContext) -> None: ...

    def on_run_completed(self, ctx: RunContext) -> None: ...

    def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None:
        self._log.error("run failed: %s", exc, extra={"langgraph_run": {"run_id": ctx.run_id}})

    def on_run_rejected(self, ctx: RunContext, reason: RunRejectedReason) -> None: ...


def test_canary_check_fails_for_a_leaky_observer() -> None:
    result = run_proof(observer=_LeakyObserver())

    with pytest.raises(AssertionError, match="payload leaked"):
        assert_payload_free(result)


class _ExcInfoLeakyObserver(_LeakyObserver):
    """Mutation: constant message, canary only in ``exc_info`` (traceback)."""

    def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None:
        self._log.error("run failed", exc_info=exc, extra={"langgraph_run": {"run_id": ctx.run_id}})


class _ExtraLeakyObserver(_LeakyObserver):
    """Mutation: constant message, canary only in an extra attribute outside langgraph_run."""

    def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None:
        self._log.error(
            "run failed",
            extra={"langgraph_run": {"run_id": ctx.run_id}, "detail": str(exc)},
        )


@pytest.mark.parametrize("observer_cls", [_ExcInfoLeakyObserver, _ExtraLeakyObserver])
def test_canary_check_rejects_exc_info_and_extra_field_leaks(
    observer_cls: type[_LeakyObserver],
) -> None:
    result = run_proof(observer=observer_cls())
    # The message alone is constant, so the old message-only check would pass.
    assert all(CANARY not in r.getMessage() for r in result["all_records"])

    with pytest.raises(AssertionError, match="payload leaked"):
        assert_payload_free(result)
