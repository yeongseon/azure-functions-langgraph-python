"""Credential-free, stateless model substitution; never original-provider parity."""

from collections.abc import Sequence
from typing import Self

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool


class CalculatorModel:
    def bind_tools(self, tools: Sequence[BaseTool]) -> Self:
        if {tool.name for tool in tools} != {"add", "multiply", "divide"}:
            raise RuntimeError("unexpected upstream tool definitions")
        return self

    def invoke(self, messages: Sequence[BaseMessage | dict[str, str]]) -> AIMessage:
        last = messages[-1]
        if isinstance(last, ToolMessage):
            return AIMessage(content=last.content)
        content = last["content"] if isinstance(last, dict) else last.content
        name, args = (
            ("divide", {"a": 3, "b": 0})
            if content == "Divide 3 by 0."
            else ("add", {"a": 3, "b": 4})
        )
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call-1"}])
