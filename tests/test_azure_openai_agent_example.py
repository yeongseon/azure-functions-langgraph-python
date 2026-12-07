"""Behavioural tests for the graphs hosted by the azure_openai_agent example.

They use the deterministic fake-model fallback (no Azure OpenAI / Azure Storage credentials):

* ``conversation_agent``: the same ``thread_id`` accumulates history, a different one is
  isolated, and the persisted state has the shape the native state endpoint returns.
* ``tool_calling_agent``: the scripted tool runs exactly once with the expected arguments and
  its result reaches the final answer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.example_imports import load_example_file

EXAMPLE_DIR = Path(__file__).resolve().parent.parent / "examples" / "azure_openai_agent"


@pytest.fixture()
def compiled_graph(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    module = load_example_file(EXAMPLE_DIR / "conversation_graph.py", "_conversation_graph")
    return module.compiled_graph


@pytest.fixture()
def tool_graph(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENT_MODEL_MODE", "fake")
    return load_example_file(EXAMPLE_DIR / "tool_graph.py", "_tool_graph").compiled_graph


def _human_contents(messages: list[Any]) -> list[str]:
    return [m.content for m in messages if getattr(m, "type", None) == "human"]


def test_same_thread_accumulates_history(compiled_graph: Any) -> None:
    cfg = {"configurable": {"thread_id": "alice"}}

    first = compiled_graph.invoke(
        {"messages": [{"role": "human", "content": "My name is Alice."}]}, cfg
    )
    assert _human_contents(first["messages"]) == ["My name is Alice."]

    second = compiled_graph.invoke(
        {"messages": [{"role": "human", "content": "What is my name?"}]}, cfg
    )
    # The second invocation observes state written by the first: the earlier
    # human turn is replayed by the checkpointer before the graph runs.
    assert _human_contents(second["messages"]) == ["My name is Alice.", "What is my name?"]


def test_different_thread_is_isolated(compiled_graph: Any) -> None:
    compiled_graph.invoke(
        {"messages": [{"role": "human", "content": "My name is Alice."}]},
        {"configurable": {"thread_id": "alice"}},
    )

    bob = compiled_graph.invoke(
        {"messages": [{"role": "human", "content": "What is my name?"}]},
        {"configurable": {"thread_id": "bob"}},
    )
    # Bob never sees Alice's turns — conversations are isolated per thread_id.
    assert _human_contents(bob["messages"]) == ["What is my name?"]


def test_state_snapshot_shape(compiled_graph: Any) -> None:
    cfg = {"configurable": {"thread_id": "carol"}}
    compiled_graph.invoke({"messages": [{"role": "human", "content": "hello"}]}, cfg)

    snapshot = compiled_graph.get_state(cfg)
    # Mirrors handle_state(): values is the graph state dict with messages.
    assert isinstance(snapshot.values, dict)
    assert "messages" in snapshot.values
    assert "hello" in _human_contents(snapshot.values["messages"])
    assert list(snapshot.next) == []


def _tool_messages(messages: list[Any]) -> list[Any]:
    return [m for m in messages if getattr(m, "type", None) == "tool"]


def _final_ai_content(messages: list[Any]) -> str:
    ai = [m for m in messages if getattr(m, "type", None) == "ai"]
    assert ai, "expected at least one AIMessage in the result"
    return str(ai[-1].content)


def test_tool_executes_exactly_once_with_expected_args(tool_graph: Any) -> None:
    result = tool_graph.invoke(
        {"messages": [{"role": "human", "content": "What is the status of order A1001?"}]}
    )

    tool_msgs = _tool_messages(result["messages"])
    # The scripted fake emits exactly one lookup_order call, so the ToolNode
    # runs the tool exactly once.
    assert len(tool_msgs) == 1
    # The tool ran with order_id="A1001" — its output proves both the tool and
    # the argument.
    assert tool_msgs[0].content == "Order A1001: shipped via Contoso Express, ETA 2 days."


def test_tool_result_reaches_final_answer(tool_graph: Any) -> None:
    result = tool_graph.invoke(
        {"messages": [{"role": "human", "content": "What is the status of order A1001?"}]}
    )

    # The loop closes with a final AIMessage produced after the tool result was
    # handed back to the agent.
    final = _final_ai_content(result["messages"])
    assert final
    assert isinstance(final, str)
    # The scripted final answer references the order handled by the tool.
    assert "A1001" in final
