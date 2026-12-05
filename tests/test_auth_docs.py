"""Native endpoint auth levels: the configuration documented for #952 sets the trigger levels."""

from __future__ import annotations

from typing import TypedDict

import azure.functions as func
from azure.functions.decorators.http import HttpTrigger
from langgraph.graph import END, START, StateGraph
import pytest

from azure_functions_langgraph import LangGraphApp


class _State(TypedDict, total=False):
    x: str


def _compiled_graph() -> object:
    builder = StateGraph(_State)
    builder.add_node("n", lambda state: {"x": "ok"})
    builder.add_edge(START, "n")
    builder.add_edge("n", END)
    return builder.compile()


def _trigger_levels(app: LangGraphApp) -> dict[str, func.AuthLevel | None]:
    levels: dict[str, func.AuthLevel | None] = {}
    for function in app.function_app.get_functions():
        trigger = function.get_trigger()
        name = function.get_function_name()
        assert isinstance(trigger, HttpTrigger) and name is not None
        levels[name] = trigger.auth_level
    return levels


def test_documented_configuration_sets_the_trigger_levels_it_describes() -> None:
    # Given: the configuration shown on the page, with real compiled graphs
    graph = _compiled_graph()
    with pytest.warns(UserWarning, match="overrides auth_level to ANONYMOUS"):
        app = LangGraphApp(auth_level=func.AuthLevel.FUNCTION)
        app.register(graph=graph, name="agent")
        app.register(graph=graph, name="demo", auth_level=func.AuthLevel.ANONYMOUS)

    # When: reading each route's trigger binding, as the page says a test can
    levels = _trigger_levels(app)

    # Then: the app default and the per-graph override apply, and the health route stays anonymous
    assert levels["aflg_agent_invoke"] == func.AuthLevel.FUNCTION
    assert levels["aflg_demo_invoke"] == func.AuthLevel.ANONYMOUS
    assert levels["aflg_health"] == func.AuthLevel.ANONYMOUS
