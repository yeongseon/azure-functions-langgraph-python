"""Tests for LangGraphApp core functionality."""

from __future__ import annotations

import dataclasses
import json
import operator
from typing import Annotated, Any
from unittest.mock import MagicMock
import warnings

import azure.functions as func
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph, add_messages
import pytest
from typing_extensions import TypedDict

from azure_functions_langgraph._execution_plan import extract_thread_id
from azure_functions_langgraph.app import LangGraphApp
from azure_functions_langgraph.observability import RunContext
from tests import conftest
from tests.conftest import (
    FakeCompiledGraph,
    FakeFailingGraph,
    FakeFailingStatefulGraph,
    FakeInvokeOnlyGraph,
    FakeNotFoundStatefulGraph,
    FakeStatefulGraph,
)


class OverwriteState(TypedDict):
    messages: list[dict[str, Any]]


class OperatorAddState(TypedDict):
    messages: Annotated[list[dict[str, Any]], operator.add]


class FormattedMessagesState(TypedDict):
    messages: Annotated[list[Any], add_messages(format="langchain-openai")]


class MessagesEchoGraph:
    """Real LangGraph graph over ``MessagesState`` that counts executed runs."""

    checkpointer = None

    def __init__(self, state: Any = MessagesState) -> None:
        self.calls = 0

        def respond(state: Any) -> dict[str, Any]:
            self.calls += 1
            return {"messages": [AIMessage(content="ok")]}

        builder = StateGraph(state)
        builder.add_node("respond", respond)
        builder.add_edge(START, "respond")
        builder.add_edge("respond", END)
        self._graph = builder.compile()
        self.channels = self._graph.channels

    def invoke(self, input: Any, config: Any = None) -> Any:
        return self._graph.invoke(input, config)

    def stream(self, input: Any, config: Any = None, stream_mode: Any = "values") -> Any:
        return self._graph.stream(input, config, stream_mode=stream_mode)


# ------------------------------------------------------------------
# Registration tests
# ------------------------------------------------------------------


class TestRegistration:
    def test_default_auth_level_is_function(self) -> None:
        """Default auth_level is FUNCTION so deployed endpoints require a function key."""
        app = LangGraphApp()
        assert app.auth_level == func.AuthLevel.FUNCTION

    def test_warns_for_anonymous_auth_level(self) -> None:
        """Passing auth_level=ANONYMOUS emits an unconditional UserWarning."""
        with pytest.warns(UserWarning, match="ANONYMOUS auth") as record:
            app = LangGraphApp(auth_level=func.AuthLevel.ANONYMOUS)
        assert app.auth_level == func.AuthLevel.ANONYMOUS
        # Message points users at the recommended remediation.
        message = str(record[0].message)
        assert "LangGraphApp(auth_level=func.AuthLevel.FUNCTION)" in message
        assert "Production authentication" in message

    def test_warns_anonymous_regardless_of_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Warning must fire even outside an Azure Functions environment."""
        monkeypatch.delenv("AZURE_FUNCTIONS_ENVIRONMENT", raising=False)
        with pytest.warns(UserWarning, match="ANONYMOUS auth"):
            LangGraphApp(auth_level=func.AuthLevel.ANONYMOUS)

    def test_no_warning_for_function_auth_level(self) -> None:
        """Passing (or defaulting to) FUNCTION does not emit a UserWarning."""
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # any warning becomes a test failure
            LangGraphApp()
            LangGraphApp(auth_level=func.AuthLevel.FUNCTION)

    def test_register_single_graph(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        assert "agent" in app._registrations

    def test_register_multiple_graphs(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent1")
        app.register(graph=FakeCompiledGraph(), name="agent2")
        assert len(app._registrations) == 2

    def test_register_duplicate_raises(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        with pytest.raises(ValueError, match="already registered"):
            app.register(graph=fake_graph, name="agent")

    def test_register_with_description(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent", description="My agent")
        assert app._registrations["agent"].description == "My agent"

    def test_register_invoke_only_mode(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent", stream=False)
        assert app._registrations["agent"].stream_enabled is False

    def test_register_invalid_graph_raises(self) -> None:
        app = LangGraphApp()
        with pytest.raises(TypeError, match="invoke"):
            app.register(graph="not a graph", name="bad")

    def test_register_invoke_only_graph(self, fake_invoke_only_graph: FakeInvokeOnlyGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_invoke_only_graph, name="invoke_only")
        assert "invoke_only" in app._registrations

    def test_register_async_only_graph_allowed_without_platform_compat(self) -> None:
        """An async-only graph registers fine on the native (non-platform) app."""

        class _AsyncOnlyGraph:
            checkpointer = None

            async def ainvoke(
                self, input: dict[str, Any], config: dict[str, Any] | None = None
            ) -> dict[str, Any]:
                return {"ok": True}

            async def astream(
                self,
                input: dict[str, Any],
                config: dict[str, Any] | None = None,
                stream_mode: str = "values",
            ) -> Any:
                yield {"ok": True}

        app = LangGraphApp()
        app.register(graph=_AsyncOnlyGraph(), name="async_only")
        assert "async_only" in app._registrations

    def test_register_async_only_graph_rejected_with_platform_compat(self) -> None:
        """platform_compat rejects async-only graphs: Platform runs call sync invoke()."""

        class _AsyncOnlyGraph:
            checkpointer = None

            async def ainvoke(
                self, input: dict[str, Any], config: dict[str, Any] | None = None
            ) -> dict[str, Any]:
                return {"ok": True}

            async def astream(
                self,
                input: dict[str, Any],
                config: dict[str, Any] | None = None,
                stream_mode: str = "values",
            ) -> Any:
                yield {"ok": True}

        app = LangGraphApp(platform_compat=True)
        with pytest.raises(TypeError, match="only async methods"):
            app.register(graph=_AsyncOnlyGraph(), name="async_only")
        assert "async_only" not in app._registrations

    def test_register_sync_graph_allowed_with_platform_compat(
        self, fake_graph: FakeCompiledGraph
    ) -> None:
        """A graph exposing sync invoke() is accepted under platform_compat."""
        app = LangGraphApp(platform_compat=True)
        app.register(graph=fake_graph, name="agent")
        assert "agent" in app._registrations

    def test_register_with_auth_level_override(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=fake_graph, name="agent", auth_level=func.AuthLevel.ADMIN)
        assert app._registrations["agent"].auth_level == func.AuthLevel.ADMIN

    def test_register_auth_level_defaults_to_none(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        assert app._registrations["agent"].auth_level is None

    def test_register_anonymous_auth_override(self, fake_graph: FakeCompiledGraph) -> None:
        """AuthLevel.ANONYMOUS is falsy-ish; ensure 'is not None' check preserves it."""
        app = LangGraphApp(auth_level=func.AuthLevel.ADMIN)
        app.register(graph=fake_graph, name="agent", auth_level=func.AuthLevel.ANONYMOUS)
        assert app._registrations["agent"].auth_level == func.AuthLevel.ANONYMOUS


# ------------------------------------------------------------------
# Per-graph auth level tests
# ------------------------------------------------------------------


class TestPerGraphAuth:
    """Verify per-graph auth_level overrides propagate to Azure Functions routes."""

    @staticmethod
    def _get_trigger_auth(fa: func.FunctionApp, fn_name: str) -> func.AuthLevel:
        """Extract the auth_level from a registered function's HTTP trigger."""
        # Reset bindings cache to avoid duplicate-name validation on repeat calls
        fa.functions_bindings = {}
        for f in fa.get_functions():
            if f.get_function_name() == fn_name:
                return f.get_trigger().auth_level  # type: ignore[union-attr, no-any-return]
        raise ValueError(f"Function {fn_name!r} not found")

    def test_per_graph_auth_overrides_invoke_and_stream_routes(self) -> None:
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=FakeCompiledGraph(), name="secure", auth_level=func.AuthLevel.ADMIN)
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_secure_invoke") == func.AuthLevel.ADMIN
        assert self._get_trigger_auth(fa, "aflg_secure_stream") == func.AuthLevel.ADMIN

    def test_fallback_to_app_auth_when_none(self) -> None:
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=FakeCompiledGraph(), name="default")
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_default_invoke") == func.AuthLevel.FUNCTION
        assert self._get_trigger_auth(fa, "aflg_default_stream") == func.AuthLevel.FUNCTION

    def test_anonymous_override_is_preserved(self) -> None:
        """AuthLevel.ANONYMOUS must not be swallowed by falsy check."""
        app = LangGraphApp(auth_level=func.AuthLevel.ADMIN)
        app.register(graph=FakeCompiledGraph(), name="public", auth_level=func.AuthLevel.ANONYMOUS)
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_public_invoke") == func.AuthLevel.ANONYMOUS
        assert self._get_trigger_auth(fa, "aflg_public_stream") == func.AuthLevel.ANONYMOUS

    def test_mixed_graphs_use_correct_auth(self) -> None:
        """Two graphs: one with override, one with default — each gets correct auth."""
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=FakeCompiledGraph(), name="private", auth_level=func.AuthLevel.ADMIN)
        app.register(graph=FakeCompiledGraph(), name="default")
        fa = app.function_app
        # Private graph → ADMIN
        assert self._get_trigger_auth(fa, "aflg_private_invoke") == func.AuthLevel.ADMIN
        assert self._get_trigger_auth(fa, "aflg_private_stream") == func.AuthLevel.ADMIN
        # Default graph → FUNCTION (app-level)
        assert self._get_trigger_auth(fa, "aflg_default_invoke") == func.AuthLevel.FUNCTION
        assert self._get_trigger_auth(fa, "aflg_default_stream") == func.AuthLevel.FUNCTION

    def test_health_uses_health_auth_level(self) -> None:
        """Health endpoint must use health_auth_level, not app-level auth."""
        app = LangGraphApp(
            auth_level=func.AuthLevel.FUNCTION,
            health_auth_level=func.AuthLevel.ADMIN,
        )
        app.register(graph=FakeCompiledGraph(), name="agent")
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_health") == func.AuthLevel.ADMIN

    def test_health_details_defaults_to_app_auth_level(self) -> None:
        """/health/details defaults to the (protected) app-level auth_level."""
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=FakeCompiledGraph(), name="agent")
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_health_details") == func.AuthLevel.FUNCTION
        assert self._get_trigger_auth(fa, "aflg_health") == func.AuthLevel.ANONYMOUS

    def test_health_details_uses_explicit_override(self) -> None:
        """health_details_auth_level overrides the app-level default."""
        app = LangGraphApp(
            auth_level=func.AuthLevel.FUNCTION,
            health_details_auth_level=func.AuthLevel.ADMIN,
        )
        app.register(graph=FakeCompiledGraph(), name="agent")
        fa = app.function_app
        assert self._get_trigger_auth(fa, "aflg_health_details") == func.AuthLevel.ADMIN
        assert self._get_trigger_auth(fa, "aflg_health") == func.AuthLevel.ANONYMOUS


# ------------------------------------------------------------------
# Function app creation tests
# ------------------------------------------------------------------


class TestFunctionApp:
    def test_function_app_is_cached(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        fa1 = app.function_app
        fa2 = app.function_app
        assert isinstance(fa1, func.FunctionApp)
        assert fa1 is fa2

    def test_cache_invalidated_on_register(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent1")
        fa1 = app.function_app
        app.register(graph=FakeCompiledGraph(), name="agent2")
        fa2 = app.function_app
        assert fa1 is not fa2

    def test_multi_graph_routes_are_independent(self) -> None:
        """Regression: each graph's handlers must close over own registration."""
        graph_a = FakeCompiledGraph()
        graph_b = FakeCompiledGraph()
        la = LangGraphApp()
        la.register(graph=graph_a, name="alpha")
        la.register(graph=graph_b, name="beta")
        req_alpha = func.HttpRequest(
            method="POST",
            url="/api/graphs/alpha/invoke",
            body=json.dumps({"input": {"messages": []}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        req_beta = func.HttpRequest(
            method="POST",
            url="/api/graphs/beta/invoke",
            body=json.dumps({"input": {"messages": []}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        resp_a = la._handle_invoke(req_alpha, la._registrations["alpha"])
        resp_b = la._handle_invoke(req_beta, la._registrations["beta"])
        assert resp_a.status_code == 200
        assert resp_b.status_code == 200
        # Verify they used different registrations (closure correctness)
        assert la._registrations["alpha"].graph is graph_a
        assert la._registrations["beta"].graph is graph_b

    def test_openapi_route_not_registered(self) -> None:
        """Verify deprecated openapi.json route is no longer registered."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")

        fa = app.function_app
        function_names = [fn.get_function_name() for fn in fa.get_functions()]

        assert "aflg_openapi" not in function_names


# ------------------------------------------------------------------
# Invoke handler tests
# ------------------------------------------------------------------


def test_per_graph_anonymous_override_warns() -> None:
    app = LangGraphApp()
    with pytest.warns(UserWarning, match="overrides auth_level to ANONYMOUS"):
        app.register(
            graph=FakeCompiledGraph(),
            name="public",
            auth_level=func.AuthLevel.ANONYMOUS,
        )


class TestInvokeHandler:
    def _make_request(self, body: dict[str, Any]) -> func.HttpRequest:
        return func.HttpRequest(
            method="POST",
            url="/api/graphs/agent/invoke",
            body=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )

    def test_invoke_success(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = self._make_request({"input": {"messages": [{"role": "human", "content": "hi"}]}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        data = json.loads(resp.get_body())
        assert "output" in data

    def test_invoke_with_config(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = self._make_request(
            {
                "input": {"messages": []},
                "config": {"configurable": {"thread_id": "t1"}},
            }
        )
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200

    def test_invoke_invalid_json(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = func.HttpRequest(
            method="POST",
            url="/api/graphs/agent/invoke",
            body=b"not json",
            headers={"Content-Type": "application/json"},
        )
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 400
        data = json.loads(resp.get_body())
        assert data["error"] == "error"

    def test_invoke_validation_error(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        # Missing required 'input' field
        req = self._make_request({"not_input": "bad"})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 422

    def test_invoke_graph_failure(self) -> None:
        class ExplodingGraph:
            checkpointer = None

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                raise RuntimeError("database password leaked")

        app = LangGraphApp()
        app.register(graph=ExplodingGraph(), name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 500
        data = json.loads(resp.get_body())
        assert data["detail"] == "Graph execution failed"
        assert "database password leaked" not in data["detail"]

    def test_invoke_non_dict_result(self) -> None:
        """Graph returning non-dict result is wrapped in {'result': ...}."""

        class StringGraph:
            checkpointer = None

            def invoke(self, input: dict[str, Any], config: Any = None) -> str:
                return "hello"

            def stream(
                self,
                input: dict[str, Any],
                config: Any = None,
                stream_mode: str = "values",
            ) -> Any:
                yield {"data": "chunk"}

        app = LangGraphApp()
        app.register(graph=StringGraph(), name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        data = json.loads(resp.get_body())
        assert data["output"]["result"] == "hello"

    def test_invoke_pydantic_basemodel_result(self) -> None:
        """Graph returning a Pydantic BaseModel is serialized via model_dump."""
        from pydantic import BaseModel

        class OutputModel(BaseModel):
            answer: str = "42"
            score: float = 0.99

        class ModelGraph:
            checkpointer = None

            def invoke(self, input: dict[str, Any], config: Any = None) -> Any:
                return OutputModel()

            def stream(
                self,
                input: dict[str, Any],
                config: Any = None,
                stream_mode: str = "values",
            ) -> Any:
                yield {"data": "chunk"}

        app = LangGraphApp()
        app.register(graph=ModelGraph(), name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        data = json.loads(resp.get_body())
        assert data["output"] == {"answer": "42", "score": 0.99}

    def test_invoke_dataclass_result(self) -> None:
        """Graph returning a dataclass is serialized via dataclasses.asdict."""

        @dataclasses.dataclass
        class OutputDC:
            answer: str = "42"
            score: float = 0.99

        class DCGraph:
            checkpointer = None

            def invoke(self, input: dict[str, Any], config: Any = None) -> Any:
                return OutputDC()

            def stream(
                self,
                input: dict[str, Any],
                config: Any = None,
                stream_mode: str = "values",
            ) -> Any:
                yield {"data": "chunk"}

        app = LangGraphApp()
        app.register(graph=DCGraph(), name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        data = json.loads(resp.get_body())
        assert data["output"] == {"answer": "42", "score": 0.99}


# ------------------------------------------------------------------
# Stream handler tests
# ------------------------------------------------------------------


class TestStreamHandler:
    def _make_request(self, body: dict[str, Any]) -> func.HttpRequest:
        return func.HttpRequest(
            method="POST",
            url="/api/graphs/agent/stream",
            body=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )

    def test_stream_success(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200
        assert resp.mimetype == "text/event-stream"
        body = resp.get_body().decode()
        assert body.count("event: data") == 2
        assert body.count("event: end") == 1

    def test_stream_with_custom_mode(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = self._make_request({"input": {"messages": []}, "stream_mode": "updates"})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200

    def test_stream_invalid_json(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = func.HttpRequest(
            method="POST",
            url="/api/graphs/agent/stream",
            body=b"bad",
            headers={"Content-Type": "application/json"},
        )
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 400

    def test_stream_graph_failure(self, fake_failing_graph: FakeFailingGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_failing_graph, name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200  # SSE always 200, error is in the stream
        body = resp.get_body().decode()
        assert "event: error" in body
        assert '"error": "stream processing failed"' in body
        assert "Stream execution failed" not in body

    def test_stream_enforces_bounded_buffer(self) -> None:
        large_events = [
            {"messages": [{"role": "assistant", "content": "x" * 400}]},
            {"messages": [{"role": "assistant", "content": "y" * 400}]},
            {"messages": [{"role": "assistant", "content": "z" * 400}]},
        ]
        app = LangGraphApp(max_stream_response_bytes=700)
        app.register(graph=FakeCompiledGraph(stream_results=large_events), name="agent")
        req = self._make_request({"input": {"messages": []}})

        resp = app._handle_stream(req, app._registrations["agent"])

        assert resp.status_code == 200
        body = resp.get_body().decode()
        assert "event: data" in body
        assert "event: error" in body
        assert "exceeded max buffered size" in body
        assert body.count("event: data") == 1

    def test_stream_invoke_only_graph_returns_501(
        self, fake_invoke_only_graph: FakeInvokeOnlyGraph
    ) -> None:
        app = LangGraphApp()
        app.register(graph=fake_invoke_only_graph, name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 501

    def test_stream_returns_501_when_registered_in_invoke_only_mode(self) -> None:
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent", stream=False)
        req = self._make_request({"input": {"messages": []}})

        resp = app._handle_stream(req, app._registrations["agent"])

        assert resp.status_code == 501
        payload = json.loads(resp.get_body())
        assert "invoke-only" in payload["detail"]

    def test_stream_rejects_nan_in_output(self) -> None:
        """Non-finite floats must not produce invalid JSON in SSE."""
        nan_events = [{"value": float("nan")}]
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(stream_results=nan_events), name="agent")
        req = self._make_request({"input": {"messages": []}})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200
        body = resp.get_body().decode()
        # NaN chunk should trigger error event, not produce invalid JSON
        assert "event: error" in body
        assert "NaN" not in body.split("event: error")[0]  # no raw NaN before error


# ------------------------------------------------------------------
# State handler tests
# ------------------------------------------------------------------


class TestStateHandler:
    @staticmethod
    def _make_state_request(thread_id: str = "t1") -> func.HttpRequest:
        return func.HttpRequest(
            method="GET",
            url=f"/api/graphs/agent/threads/{thread_id}/state",
            body=b"",
            route_params={"thread_id": thread_id},
        )

    def test_state_returns_values_and_next(self) -> None:
        from tests.conftest import _FakeStateSnapshot

        snapshot = _FakeStateSnapshot(
            values={"count": 42},
            next_nodes=("agent", "tool"),
            metadata={"step": 3},
        )
        graph = FakeStatefulGraph(state_snapshot=snapshot)
        app = LangGraphApp()
        app.register(graph=graph, name="agent")
        req = self._make_state_request("t1")
        resp = app._handle_state(req, app._registrations["agent"])
        assert resp.status_code == 200
        data = json.loads(resp.get_body())
        assert data["values"] == {"count": 42}
        assert data["next"] == ["agent", "tool"]
        assert data["metadata"] == {"step": 3}

    def test_state_non_stateful_graph_returns_409(self, fake_graph: FakeCompiledGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_graph, name="agent")
        req = self._make_state_request("t1")
        resp = app._handle_state(req, app._registrations["agent"])
        assert resp.status_code == 409
        data = json.loads(resp.get_body())
        assert "does not support state" in data["detail"]

    def test_state_missing_thread_id(self, fake_stateful_graph: FakeStatefulGraph) -> None:
        app = LangGraphApp()
        app.register(graph=fake_stateful_graph, name="agent")
        req = func.HttpRequest(
            method="GET",
            url="/api/graphs/agent/threads//state",
            body=b"",
            route_params={},
        )
        resp = app._handle_state(req, app._registrations["agent"])
        assert resp.status_code == 400
        data = json.loads(resp.get_body())
        assert "Missing thread_id" in data["detail"]

    def test_state_get_state_unexpected_error_returns_500(
        self, fake_failing_stateful_graph: FakeFailingStatefulGraph
    ) -> None:
        """Unexpected errors (not KeyError/ValueError) must return 500, not 404."""
        app = LangGraphApp()
        app.register(graph=fake_failing_stateful_graph, name="agent")
        req = self._make_state_request("bad_thread")
        resp = app._handle_state(req, app._registrations["agent"])
        assert resp.status_code == 500
        data = json.loads(resp.get_body())
        assert "Internal error" in data["detail"]
        # Must NOT leak internal error message
        assert "Checkpointer unavailable" not in data["detail"]

    def test_state_thread_not_found_returns_404(
        self, fake_not_found_stateful_graph: FakeNotFoundStatefulGraph
    ) -> None:
        """KeyError from get_state should return 404 (thread not found)."""
        app = LangGraphApp()
        app.register(graph=fake_not_found_stateful_graph, name="agent")
        req = self._make_state_request("missing-thread")
        resp = app._handle_state(req, app._registrations["agent"])
        assert resp.status_code == 404
        data = json.loads(resp.get_body())
        assert "not found" in data["detail"]

    def test_state_route_only_registered_for_stateful_graph(self) -> None:
        """State route should only exist for graphs satisfying StatefulGraph."""
        app = LangGraphApp()
        app.register(graph=FakeStatefulGraph(), name="stateful")
        app.register(graph=FakeCompiledGraph(), name="basic")
        fa = app.function_app
        fa.functions_bindings = {}
        fn_names = [f.get_function_name() for f in fa.get_functions()]
        assert "aflg_stateful_state" in fn_names
        assert "aflg_basic_state" not in fn_names

    def test_state_uses_per_graph_auth(self) -> None:
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(
            graph=FakeStatefulGraph(),
            name="agent",
            auth_level=func.AuthLevel.ADMIN,
        )
        fa = app.function_app
        fa.functions_bindings = {}
        for f in fa.get_functions():
            if f.get_function_name() == "aflg_agent_state":
                assert f.get_trigger().auth_level == func.AuthLevel.ADMIN  # type: ignore[union-attr]
                break
        else:
            pytest.fail("State function not found")


# ------------------------------------------------------------------
# HTTP Handler tests for uncovered lines
# ------------------------------------------------------------------


class TestHealthEndpointHTTPHandler:
    """Test health endpoint via actual HTTP request dispatch."""

    @staticmethod
    def _call_health_fn(fa: func.FunctionApp, function_name: str) -> func.HttpResponse:
        route = "health/details" if function_name == "aflg_health_details" else "health"
        for fn in fa.get_functions():
            if fn.get_function_name() == function_name:
                health_fn = fn.get_user_function()
                req = func.HttpRequest(
                    method="GET",
                    url=f"http://localhost:7071/api/{route}",
                    body=b"",
                )
                response: func.HttpResponse = health_fn(req)
                return response
        raise AssertionError(f"{function_name} function not found")

    def test_health_endpoint_returns_minimal_status(self) -> None:
        """Anonymous /health returns only status, never graph inventory."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(checkpointer=MagicMock()), name="secret_agent")
        resp = self._call_health_fn(app.function_app, "aflg_health")
        assert resp.status_code == 200
        body = json.loads(resp.get_body())
        assert body == {"status": "ok"}
        assert "graphs" not in body

    def test_health_details_with_no_graphs(self) -> None:
        """Detailed endpoint works even with no registered graphs."""
        app = LangGraphApp()
        resp = self._call_health_fn(app.function_app, "aflg_health_details")
        assert resp.status_code == 200
        body = json.loads(resp.get_body())
        assert body["status"] == "ok"
        assert body["graphs"] == []

    def test_health_details_with_graphs_no_checkpointer(self) -> None:
        """Detailed endpoint lists graphs without checkpointer marker."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(checkpointer=None), name="agent1")
        app.register(graph=FakeCompiledGraph(checkpointer=None), name="agent2")
        resp = self._call_health_fn(app.function_app, "aflg_health_details")
        body = json.loads(resp.get_body())
        assert len(body["graphs"]) == 2
        assert body["graphs"][0]["name"] == "agent1"
        assert body["graphs"][0]["has_checkpointer"] is False
        assert body["graphs"][1]["name"] == "agent2"
        assert body["graphs"][1]["has_checkpointer"] is False

    def test_health_details_with_graphs_with_checkpointer(self) -> None:
        """Detailed endpoint marks graphs with checkpointer."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(checkpointer=MagicMock()), name="stateful_agent")
        resp = self._call_health_fn(app.function_app, "aflg_health_details")
        body = json.loads(resp.get_body())
        assert len(body["graphs"]) == 1
        assert body["graphs"][0]["name"] == "stateful_agent"
        assert body["graphs"][0]["has_checkpointer"] is True


class TestStreamValidationError:
    """Test stream endpoint validation error path (lines 266-267)."""

    def test_stream_with_invalid_body_returns_422(self) -> None:
        """Stream endpoint should return 422 on invalid request model."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")

        # Create request with missing required 'input' field
        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/stream",
            body=json.dumps({"not_input": "bad"}).encode(),
        )
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 422

    def test_invoke_validation_error_does_not_expose_input(self) -> None:
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")
        secret = "credential-secret-565"
        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/invoke",
            body=json.dumps({"input": secret}).encode(),
        )

        resp = app._handle_invoke(req, app._registrations["agent"])

        assert resp.status_code == 422
        body = json.loads(resp.get_body())
        assert body["detail"] == [{"loc": ["input"], "type": "dict_type"}]
        assert secret not in resp.get_body().decode()

    @pytest.mark.parametrize(
        ("messages", "loc"),
        [
            ([{"role": "human", "content": 123}], ["body", "input", "messages", 0]),
            ([{"role": "wizard", "content": "hi"}], ["body", "input", "messages", 0]),
            ([{"role": "human"}], ["body", "input", "messages", 0]),
            ([{"content": "hi"}], ["body", "input", "messages", 0]),
            ([123], ["body", "input", "messages", 0]),
            ([["human"]], ["body", "input", "messages", 0]),
            ([None], ["body", "input", "messages", 0]),
            (
                [{"role": "human", "content": "ok"}, {"role": "wizard", "content": "x"}],
                ["body", "input", "messages", 1],
            ),
            (123, ["body", "input", "messages"]),
        ],
        ids=[
            "non-string-content",
            "unknown-role",
            "missing-content",
            "missing-role",
            "number-item",
            "short-tuple",
            "null-item",
            "second-item-bad",
            "number-messages",
        ],
    )
    @pytest.mark.parametrize("route", ["invoke", "stream"])
    def test_malformed_input_messages_are_rejected_before_execution(
        self, route: str, messages: Any, loc: list[str | int]
    ) -> None:
        rejected: list[str] = []

        class Observer:
            def on_run_started(self, ctx: RunContext) -> None: ...

            def on_run_completed(self, ctx: RunContext) -> None: ...
            def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None: ...
            def on_run_rejected(self, ctx: RunContext, reason: str) -> None:
                rejected.append(reason)

        graph = MessagesEchoGraph()
        app = LangGraphApp(observer=Observer())
        app.register(graph=graph, name="agent")
        canary = "canary-1254"
        bad = json.dumps({"input": {"messages": messages}}).replace("wizard", canary)
        req = func.HttpRequest(
            method="POST",
            url=f"http://localhost:7071/api/graphs/agent/{route}",
            body=bad.encode(),
        )

        handler = app._handle_invoke if route == "invoke" else app._handle_stream
        resp = handler(req, app._registrations["agent"])

        assert resp.status_code == 422
        body = json.loads(resp.get_body())
        assert body["error"] == "error"
        assert body["detail"] == [{"loc": loc, "type": "invalid_message"}]
        assert canary not in resp.get_body().decode()
        assert graph.calls == 0
        assert rejected == ["invalid_request"]

    @pytest.mark.parametrize("route", ["invoke", "stream"])
    def test_configured_add_messages_channel_is_preflighted(self, route: str) -> None:
        graph = MessagesEchoGraph(FormattedMessagesState)
        app = LangGraphApp()
        app.register(graph=graph, name="agent")
        handler = app._handle_invoke if route == "invoke" else app._handle_stream
        url = f"http://localhost:7071/api/graphs/agent/{route}"

        def post(messages: Any) -> func.HttpResponse:
            body = json.dumps({"input": {"messages": messages}}).encode()
            return handler(
                func.HttpRequest(method="POST", url=url, body=body), app._registrations["agent"]
            )

        bad = post([{"role": "human", "content": 123}])
        assert bad.status_code == 422
        assert json.loads(bad.get_body())["detail"] == [
            {"loc": ["body", "input", "messages", 0], "type": "invalid_message"}
        ]
        assert graph.calls == 0

        assert post([{"role": "human", "content": "hi"}]).status_code == 200
        assert graph.calls == 1

    @pytest.mark.parametrize("route", ["invoke", "stream"])
    def test_messages_key_of_a_protocol_only_graph_is_not_preflighted(self, route: str) -> None:
        calls: list[Any] = []

        class CustomGraph(FakeCompiledGraph):
            def invoke(self, input: Any, config: Any = None) -> Any:
                calls.append(input)
                return {"ok": True}

            def stream(self, input: Any, config: Any = None, stream_mode: Any = "values") -> Any:
                calls.append(input)
                yield {"ok": True}

        app = LangGraphApp()
        app.register(graph=CustomGraph(), name="agent")
        payload = {"messages": [{"kind": "tool-output", "payload": {"answer": 42}}]}
        req = func.HttpRequest(
            method="POST",
            url=f"http://localhost:7071/api/graphs/agent/{route}",
            body=json.dumps({"input": payload}).encode(),
        )

        handler = app._handle_invoke if route == "invoke" else app._handle_stream
        resp = handler(req, app._registrations["agent"])

        assert resp.status_code == 200
        assert calls == [payload]

    @pytest.mark.parametrize("route", ["invoke", "stream"])
    @pytest.mark.parametrize("state", [OverwriteState, OperatorAddState])
    def test_non_add_messages_channel_of_a_langgraph_graph_is_not_preflighted(
        self, route: str, state: Any
    ) -> None:
        calls: list[Any] = []

        def node(state: Any) -> dict[str, Any]:
            calls.append(state["messages"])
            return {}

        builder = StateGraph(state)
        builder.add_node("node", node)
        builder.add_edge(START, "node")
        builder.add_edge("node", END)
        app = LangGraphApp()
        app.register(graph=builder.compile(), name="agent")
        payload = [{"kind": "tool-output", "payload": {"answer": 42}}]
        req = func.HttpRequest(
            method="POST",
            url=f"http://localhost:7071/api/graphs/agent/{route}",
            body=json.dumps({"input": {"messages": payload}}).encode(),
        )

        handler = app._handle_invoke if route == "invoke" else app._handle_stream
        resp = handler(req, app._registrations["agent"])

        assert resp.status_code == 200
        assert calls == [payload]

    @pytest.mark.parametrize(
        "messages",
        [
            [],
            "hello",
            {"role": "human", "content": "hi"},
            ["hello", ("ai", "yo"), ["human", "hey"]],
            [{"type": "human", "content": [{"type": "text", "text": "hi"}]}],
            [{"role": "assistant", "content": "hi"}, {"role": "system", "content": "be nice"}],
        ],
    )
    def test_valid_input_messages_reach_the_graph(self, messages: Any) -> None:
        graph = MessagesEchoGraph()
        app = LangGraphApp()
        app.register(graph=graph, name="agent")
        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/invoke",
            body=json.dumps({"input": {"messages": messages}}).encode(),
        )

        resp = app._handle_invoke(req, app._registrations["agent"])

        assert resp.status_code == 200
        assert graph.calls == 1

    def test_failed_response_and_observer_share_request_id(self) -> None:
        class Observer:
            rejected: list[RunContext] = []

            def on_run_started(self, ctx: RunContext) -> None: ...
            def on_run_completed(self, ctx: RunContext) -> None: ...
            def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None: ...
            def on_run_rejected(self, ctx: RunContext, reason: str) -> None:
                self.rejected.append(ctx)

        observer = Observer()
        app = LangGraphApp(observer=observer)
        app.register(graph=FakeCompiledGraph(), name="agent")
        request_id = "safe-request-570"
        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/invoke",
            body=json.dumps({"input": "invalid"}).encode(),
            headers={"x-request-id": request_id},
        )

        response = app._handle_invoke(req, app._registrations["agent"])

        assert response.headers["X-Request-ID"] == request_id
        assert json.loads(response.get_body())["request_id"] == request_id
        assert observer.rejected[0].run_id == request_id

    def test_request_payload_cannot_set_invocation_id(self) -> None:
        class Observer:
            started: list[RunContext] = []

            def on_run_started(self, ctx: RunContext) -> None:
                self.started.append(ctx)

            def on_run_completed(self, ctx: RunContext) -> None: ...
            def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None: ...
            def on_run_rejected(self, ctx: RunContext, reason: str) -> None: ...

        observer = Observer()
        app = LangGraphApp(observer=observer)
        app.register(graph=FakeCompiledGraph(), name="agent")
        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/invoke",
            body=json.dumps({"input": {}, "invocation_id": "untrusted"}).encode(),
        )

        response = app._handle_invoke(req, app._registrations["agent"])

        assert response.status_code == 200
        assert observer.started[0].invocation_id is None


class TestInvokeWithEmptyInput:
    """Test invoke with empty input dict."""

    def test_invoke_with_empty_input_dict(self) -> None:
        """Invoke should handle empty input dict."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")

        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/invoke",
            body=json.dumps({"input": {}}).encode(),
        )
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        body = json.loads(resp.get_body())
        assert "output" in body


class TestStreamWithEmptyInput:
    """Test stream with empty input dict."""

    def test_stream_with_empty_input_dict(self) -> None:
        """Stream should handle empty input dict."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")

        req = func.HttpRequest(
            method="POST",
            url="http://localhost:7071/api/graphs/agent/stream",
            body=json.dumps({"input": {}}).encode(),
        )
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200
        assert resp.mimetype == "text/event-stream"


class TestMultipleGraphsStatefulNonStateful:
    """Test registering multiple stateful and non-stateful graphs together."""

    def test_mixed_stateful_and_nonstateful_graphs(self) -> None:
        """Multiple graphs with mixed stateful/non-stateful should all be registered."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="simple")
        app.register(graph=FakeStatefulGraph(), name="stateful1")
        app.register(graph=FakeCompiledGraph(), name="simple2")
        app.register(graph=FakeStatefulGraph(), name="stateful2")

        fa = app.function_app
        function_names = {fn.get_function_name() for fn in fa.get_functions()}

        # Should have invoke/stream for all, plus state for stateful graphs
        assert "aflg_simple_invoke" in function_names
        assert "aflg_simple_stream" in function_names
        assert "aflg_stateful1_state" in function_names
        assert "aflg_stateful2_state" in function_names
        # non-stateful should NOT have state endpoint
        assert "aflg_simple_state" not in function_names


class TestStateResponseEdgeCases:
    """Test StateResponse model edge cases."""

    def test_state_response_with_empty_values(self) -> None:
        """StateResponse should handle empty values dict."""
        from azure_functions_langgraph.contracts import StateResponse

        resp = StateResponse(values={})
        assert resp.values == {}
        assert resp.next == []
        assert resp.metadata is None

    def test_state_response_model_dump_all_fields(self) -> None:
        """StateResponse model_dump should include all fields."""
        from azure_functions_langgraph.contracts import StateResponse

        resp = StateResponse(values={"a": 1}, next=["node1"], metadata={"key": "value"})
        dumped = resp.model_dump()
        assert "values" in dumped
        assert "next" in dumped
        assert "metadata" in dumped
        assert dumped["values"] == {"a": 1}
        assert dumped["next"] == ["node1"]
        assert dumped["metadata"] == {"key": "value"}


class TestRegisterWithFunctionAuth:
    """Test register graph with auth_level=FUNCTION."""

    def test_register_with_function_auth_level(self) -> None:
        """Register should accept and preserve auth_level=FUNCTION."""
        with pytest.warns(UserWarning, match="ANONYMOUS auth"):
            app = LangGraphApp(auth_level=func.AuthLevel.ANONYMOUS)
        app.register(graph=FakeCompiledGraph(), name="secure", auth_level=func.AuthLevel.FUNCTION)

        reg = app._registrations["secure"]
        assert reg.auth_level == func.AuthLevel.FUNCTION


class TestHasCheckpointerEdgeCases:
    """Test _has_checkpointer helper with edge cases."""

    def test_has_checkpointer_with_string_checkpointer(self) -> None:
        """_has_checkpointer should return True for non-None checkpointer (e.g. string)."""
        from azure_functions_langgraph.app import _has_checkpointer

        class GraphWithStringCheckpointer:
            checkpointer = "memory"

        graph = GraphWithStringCheckpointer()
        assert _has_checkpointer(graph) is True

    def test_has_checkpointer_with_none(self) -> None:
        """_has_checkpointer should return False for None."""
        from azure_functions_langgraph.app import _has_checkpointer

        class GraphWithoutCheckpointer:
            checkpointer = None

        graph = GraphWithoutCheckpointer()
        assert _has_checkpointer(graph) is False

    def test_has_checkpointer_with_missing_attr(self) -> None:
        """_has_checkpointer should return False when checkpointer attr is missing."""
        from azure_functions_langgraph.app import _has_checkpointer

        class GraphWithoutAttr:
            pass

        graph = GraphWithoutAttr()
        assert _has_checkpointer(graph) is False


class TestStateEndpointEmptyMetadata:
    """Test state endpoint with empty/missing metadata in snapshot."""

    def test_state_endpoint_with_empty_metadata(self) -> None:
        """State endpoint should handle snapshot with empty metadata."""
        app = LangGraphApp()
        snapshot_empty_metadata = conftest._FakeStateSnapshot(values={"messages": []}, metadata={})
        graph = FakeStatefulGraph(state_snapshot=snapshot_empty_metadata)
        app.register(graph=graph, name="agent")

        req = func.HttpRequest(
            method="GET",
            url="http://localhost:7071/api/graphs/agent/threads/t1/state",
            body=b"",
            route_params={"thread_id": "t1"},
        )
        resp = app._handle_state(req, app._registrations["agent"])
        body = json.loads(resp.get_body())
        assert body["metadata"] is None  # Empty dict is falsy, returns None

    def test_state_endpoint_with_no_metadata_attr(self) -> None:
        """State endpoint handles snapshot with no metadata attr gracefully."""
        app = LangGraphApp()

        class FakeSnapshot:
            def __init__(self) -> None:
                self.values = {"data": "value"}
                self.next = ()

        graph = FakeStatefulGraph(state_snapshot=FakeSnapshot())  # type: ignore[arg-type]
        app.register(graph=graph, name="agent")

        req = func.HttpRequest(
            method="GET",
            url="http://localhost:7071/api/graphs/agent/threads/t1/state",
            body=b"",
            route_params={"thread_id": "t1"},
        )
        resp = app._handle_state(req, app._registrations["agent"])
        body = json.loads(resp.get_body())
        assert body["metadata"] is None


class TestVersionIsString:
    """Test that __version__ is a string."""

    def test_version_is_string(self) -> None:
        """__version__ should be a string."""
        from azure_functions_langgraph import __version__

        assert isinstance(__version__, str)
        assert len(__version__) > 0


class TestCustomRoutePrefix:
    """Test that route_prefix is configurable."""

    def test_metadata_uses_custom_route_prefix(self) -> None:
        """get_app_metadata paths should reflect a custom route_prefix."""
        app = LangGraphApp(route_prefix="/custom")
        app.register(graph=FakeCompiledGraph(), name="agent")
        metadata = app.get_app_metadata()
        assert metadata.app_routes
        assert all(r.path.startswith("/custom/") for r in metadata.app_routes)
        # Health endpoint also uses custom prefix
        health = [r for r in metadata.app_routes if "health" in r.path]
        assert health
        assert health[0].path.startswith("/custom/")

    def test_default_route_prefix(self) -> None:
        """Default route_prefix should be /api."""
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent")
        metadata = app.get_app_metadata()
        assert metadata.app_routes
        assert all(r.path.startswith("/api/") for r in metadata.app_routes)


class TestStreamDisabledNoRoute:
    """When stream=False, no stream route is registered."""

    def test_stream_false_no_stream_function(self) -> None:
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent", stream=False)
        fa = app.function_app
        fn_names = [fn.get_function_name() for fn in fa.get_functions()]
        assert "aflg_agent_stream" not in fn_names
        assert "aflg_agent_invoke" in fn_names

    def test_stream_true_has_stream_function(self) -> None:
        app = LangGraphApp()
        app.register(graph=FakeCompiledGraph(), name="agent", stream=True)
        fa = app.function_app
        fn_names = [fn.get_function_name() for fn in fa.get_functions()]
        assert "aflg_agent_stream" in fn_names


class TestNativeEndpointThreadLock:
    """Native endpoints acquire per-thread lock for checkpointed graphs."""

    def _make_request(self, body: dict[str, Any]) -> func.HttpRequest:
        return func.HttpRequest(
            method="POST",
            body=json.dumps(body).encode(),
            url="/api/graphs/agent/invoke",
            headers={"Content-Type": "application/json"},
        )

    def test_concurrent_invoke_returns_409(self) -> None:
        """Second concurrent invoke on same thread returns 409."""

        class CheckpointedGraph:
            checkpointer = object()  # truthy = has checkpointer

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"result": "ok"}

            def stream(
                self,
                input: Any,
                config: Any = None,
                stream_mode: str = "values",
            ) -> list[Any]:
                return []

        app = LangGraphApp()
        app.register(graph=CheckpointedGraph(), name="agent")
        config = {"configurable": {"thread_id": "t1"}}

        # Pre-acquire the lock through the app's own thread_lock backend to
        # simulate a concurrent request already in flight.
        assert app.thread_lock is not None
        _lock_token = app.thread_lock.acquire("agent", "t1")
        assert _lock_token
        try:
            req = self._make_request({"input": {"msg": "hi"}, "config": config})
            resp = app._handle_invoke(req, app._registrations["agent"])
            assert resp.status_code == 409
            assert "currently in use" in json.loads(resp.get_body())["detail"]
        finally:
            app.thread_lock.release("agent", "t1", _lock_token)

    def test_invoke_without_thread_id_no_lock(self) -> None:
        """Without thread_id in config, no locking occurs."""

        class CheckpointedGraph:
            checkpointer = object()

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"result": "ok"}

            def stream(
                self,
                input: Any,
                config: Any = None,
                stream_mode: str = "values",
            ) -> list[Any]:
                return []

        app = LangGraphApp()
        app.register(graph=CheckpointedGraph(), name="agent")

        req = self._make_request({"input": {"msg": "hi"}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200

    def test_custom_thread_lock_is_used(self) -> None:
        """A custom thread_lock backend receives acquire/release calls."""
        from unittest.mock import MagicMock

        class CheckpointedGraph:
            checkpointer = object()

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"result": "ok"}

            def stream(
                self,
                input: Any,
                config: Any = None,
                stream_mode: str = "values",
            ) -> list[Any]:
                return []

        custom_lock = MagicMock()
        custom_lock.acquire.return_value = "tok-123"
        app = LangGraphApp(thread_lock=custom_lock)
        app.register(graph=CheckpointedGraph(), name="agent")

        req = self._make_request(
            {"input": {"msg": "hi"}, "config": {"configurable": {"thread_id": "t1"}}}
        )
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 200
        custom_lock.acquire.assert_called_once_with("agent", "t1")
        custom_lock.release.assert_called_once_with("agent", "t1", "tok-123")

    def test_stream_uses_thread_lock(self) -> None:
        """Streaming path also routes acquire/release through thread_lock."""
        from unittest.mock import MagicMock

        class CheckpointedGraph:
            checkpointer = object()

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"result": "ok"}

            def stream(
                self,
                input: Any,
                config: Any = None,
                stream_mode: str = "values",
            ) -> list[dict[str, Any]]:
                return [{"chunk": 1}]

        custom_lock = MagicMock()
        custom_lock.acquire.return_value = "tok-456"
        app = LangGraphApp(thread_lock=custom_lock)
        app.register(graph=CheckpointedGraph(), name="agent")

        req = self._make_request(
            {"input": {"msg": "hi"}, "config": {"configurable": {"thread_id": "t1"}}}
        )
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 200
        custom_lock.acquire.assert_called_once_with("agent", "t1")
        custom_lock.release.assert_called_once_with("agent", "t1", "tok-456")


class TestExtractThreadId:
    """Tests for _extract_thread_id helper."""

    def test_no_configurable(self) -> None:
        tid, err = extract_thread_id({})
        assert tid is None
        assert err is None

    def test_configurable_none(self) -> None:
        tid, err = extract_thread_id({"configurable": None})
        assert tid is None
        assert err is None

    def test_configurable_not_dict(self) -> None:
        tid, err = extract_thread_id({"configurable": "bad-value"})
        assert tid is None
        assert err is not None
        assert "must be an object" in err

    def test_configurable_no_thread_id(self) -> None:
        tid, err = extract_thread_id({"configurable": {"model": "gpt-4"}})
        assert tid is None
        assert err is None

    def test_thread_id_not_string(self) -> None:
        tid, err = extract_thread_id({"configurable": {"thread_id": 123}})
        assert tid is None
        assert err is not None
        assert "must be a string" in err

    def test_valid_thread_id(self) -> None:
        tid, err = extract_thread_id({"configurable": {"thread_id": "t1"}})
        assert tid == "t1"
        assert err is None

    def test_empty_thread_id(self) -> None:
        tid, err = extract_thread_id({"configurable": {"thread_id": ""}})
        assert tid is None
        assert err is not None
        assert "must not be empty" in err


class TestMalformedConfigReturns400:
    """Malformed config.configurable returns 400 on invoke/stream."""

    def _make_request(self, body: dict[str, Any]) -> func.HttpRequest:
        return func.HttpRequest(
            method="POST",
            body=json.dumps(body).encode(),
            url="/api/graphs/agent/invoke",
            headers={"Content-Type": "application/json"},
        )

    def _make_graph_and_app(self) -> LangGraphApp:
        class CheckpointedGraph:
            checkpointer = object()

            def invoke(self, input: dict[str, Any], config: Any = None) -> dict[str, Any]:
                return {"result": "ok"}

            def stream(
                self,
                input: Any,
                config: Any = None,
                stream_mode: str = "values",
            ) -> list[Any]:
                return []

        app = LangGraphApp()
        app.register(graph=CheckpointedGraph(), name="agent")
        return app

    def test_invoke_configurable_not_dict_returns_400(self) -> None:
        app = self._make_graph_and_app()
        req = self._make_request({"input": {"msg": "hi"}, "config": {"configurable": "bad"}})
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 400
        assert "must be an object" in json.loads(resp.get_body())["detail"]

    def test_invoke_thread_id_not_string_returns_400(self) -> None:
        app = self._make_graph_and_app()
        body = {"input": {"msg": "hi"}, "config": {"configurable": {"thread_id": 42}}}
        req = self._make_request(body)
        resp = app._handle_invoke(req, app._registrations["agent"])
        assert resp.status_code == 400
        assert "must be a string" in json.loads(resp.get_body())["detail"]

    def test_stream_configurable_not_dict_returns_400(self) -> None:
        app = self._make_graph_and_app()
        req = self._make_request({"input": {"msg": "hi"}, "config": {"configurable": "bad"}})
        resp = app._handle_stream(req, app._registrations["agent"])
        assert resp.status_code == 400
        assert "must be an object" in json.loads(resp.get_body())["detail"]


class TestRouteNormalization:
    """route_prefix is normalized in __post_init__."""

    def test_no_leading_slash(self) -> None:
        app = LangGraphApp(route_prefix="api")
        assert app.route_prefix == "/api"

    def test_trailing_slash_stripped(self) -> None:
        app = LangGraphApp(route_prefix="/api/")
        assert app.route_prefix == "/api"

    def test_double_slash_stripped(self) -> None:
        app = LangGraphApp(route_prefix="/api//")
        assert app.route_prefix == "/api"

    def test_root_prefix(self) -> None:
        app = LangGraphApp(route_prefix="/")
        assert app.route_prefix == "/"

    def test_root_prefix_metadata_no_double_slash(self) -> None:
        """route_prefix='/' should produce /graphs/... not //graphs/..."""
        app = LangGraphApp(route_prefix="/")
        app.register(graph=FakeCompiledGraph(), name="agent")
        metadata = app.get_app_metadata()
        invoke_path = metadata.graphs["agent"].routes[0].path
        assert invoke_path == "/graphs/agent/invoke"
        assert not invoke_path.startswith("//")
        health_path = metadata.app_routes[0].path
        assert health_path == "/health"


class TestThreadLockConfig:
    """LangGraphApp thread_lock field and AZFUNC_LANGGRAPH_LOCK_BACKEND guard."""

    def test_default_is_inprocess_thread_lock(self) -> None:
        from azure_functions_langgraph.locks import InProcessThreadLock

        app = LangGraphApp()
        assert isinstance(app.thread_lock, InProcessThreadLock)

    def test_custom_thread_lock_is_preserved(self) -> None:
        """User-supplied thread_lock is not replaced by the default."""
        custom = MagicMock()
        app = LangGraphApp(thread_lock=custom)
        assert app.thread_lock is custom

    def test_env_guard_raises_when_distributed_requested_with_inprocess(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """AZFUNC_LANGGRAPH_LOCK_BACKEND=distributed with default InProcess raises."""
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "distributed")
        with pytest.raises(RuntimeError, match="AZFUNC_LANGGRAPH_LOCK_BACKEND"):
            LangGraphApp()

    def test_env_guard_case_insensitive(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "Distributed")
        with pytest.raises(RuntimeError):
            LangGraphApp()

    def test_env_guard_whitespace_tolerant(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "  distributed  ")
        with pytest.raises(RuntimeError):
            LangGraphApp()

    def test_env_guard_inprocess_value_is_allowed(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Setting AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess is a no-op."""
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "inprocess")
        # Should not raise.
        app = LangGraphApp()
        assert app.thread_lock is not None

    def test_env_guard_empty_value_is_no_op(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "")
        app = LangGraphApp()
        assert app.thread_lock is not None

    def test_env_guard_unset_is_no_op(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", raising=False)
        app = LangGraphApp()
        assert app.thread_lock is not None

    def test_env_guard_passes_when_custom_backend_supplied(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Custom (non-InProcess) backend satisfies the env-var guard."""
        monkeypatch.setenv("AZFUNC_LANGGRAPH_LOCK_BACKEND", "distributed")
        # Any non-InProcess object satisfying the protocol works.
        custom = MagicMock()
        app = LangGraphApp(thread_lock=custom)
        assert app.thread_lock is custom


class TestThreadStoreConfig:
    """Default InMemoryThreadStore guard: Azure-host warning + env fail-fast."""

    @staticmethod
    def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("WEBSITE_INSTANCE_ID", raising=False)
        monkeypatch.delenv("WEBSITE_SITE_NAME", raising=False)
        monkeypatch.delenv("AZFUNC_LANGGRAPH_THREAD_STORE", raising=False)

    def test_local_default_is_warning_free(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """No Azure host markers → default in-memory store stays silent."""
        self._clear_env(monkeypatch)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            app = LangGraphApp(platform_compat=True)
        assert app.thread_store is not None

    def test_azure_hosted_default_warns(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Azure host marker + default in-memory store → RuntimeWarning."""
        self._clear_env(monkeypatch)
        monkeypatch.setenv("WEBSITE_INSTANCE_ID", "abc123")
        app = LangGraphApp(platform_compat=True)
        with pytest.warns(RuntimeWarning, match="in-memory thread store"):
            app.function_app

    def test_azure_hosted_site_name_marker_warns(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear_env(monkeypatch)
        monkeypatch.setenv("WEBSITE_SITE_NAME", "my-func-app")
        app = LangGraphApp(platform_compat=True)
        with pytest.warns(RuntimeWarning, match="in-memory thread store"):
            app.function_app

    def test_warning_category_is_runtimewarning(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The default-store warning is a RuntimeWarning, not a UserWarning."""
        self._clear_env(monkeypatch)
        monkeypatch.setenv("WEBSITE_INSTANCE_ID", "abc123")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            LangGraphApp(platform_compat=True).function_app
        categories = {w.category for w in caught}
        assert RuntimeWarning in categories

    def test_non_platform_compat_creates_no_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear_env(monkeypatch)
        monkeypatch.setenv("WEBSITE_INSTANCE_ID", "abc123")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            app = LangGraphApp(platform_compat=False)
        assert app.thread_store is None

    def test_env_guard_raises_when_distributed_requested(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AZFUNC_LANGGRAPH_THREAD_STORE=distributed with default store raises."""
        self._clear_env(monkeypatch)
        monkeypatch.setenv("AZFUNC_LANGGRAPH_THREAD_STORE", "distributed")
        app = LangGraphApp(platform_compat=True)
        with pytest.raises(RuntimeError, match="AZFUNC_LANGGRAPH_THREAD_STORE"):
            app.function_app

    def test_env_guard_case_and_whitespace_tolerant(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._clear_env(monkeypatch)
        monkeypatch.setenv("AZFUNC_LANGGRAPH_THREAD_STORE", "  Distributed  ")
        app = LangGraphApp(platform_compat=True)
        with pytest.raises(RuntimeError):
            app.function_app

    def test_env_guard_inmemory_value_is_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Setting AZFUNC_LANGGRAPH_THREAD_STORE=inmemory is a no-op."""
        self._clear_env(monkeypatch)
        monkeypatch.setenv("AZFUNC_LANGGRAPH_THREAD_STORE", "inmemory")
        app = LangGraphApp(platform_compat=True)
        assert app.thread_store is not None

    def test_distributed_store_setter_satisfies_guard_without_warning(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._clear_env(monkeypatch)
        monkeypatch.setenv("WEBSITE_INSTANCE_ID", "abc123")
        monkeypatch.setenv("AZFUNC_LANGGRAPH_THREAD_STORE", "distributed")
        store = MagicMock()

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            app = LangGraphApp(platform_compat=True)
            app.thread_store = store
            app.function_app

        assert app.thread_store is store

    def test_thread_store_setter_invalidates_built_function_app(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._clear_env(monkeypatch)
        app = LangGraphApp(platform_compat=True)
        original_function_app = app.function_app

        app.thread_store = MagicMock()

        assert app.function_app is not original_function_app
