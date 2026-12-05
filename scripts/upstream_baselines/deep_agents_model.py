"""Offline provider/service substitutions for the official research quickstart."""

from collections.abc import Callable, Sequence
from typing import Final

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from pydantic import JsonValue

FACT: Final = "LangGraph is a framework for building stateful agents."
FILE: Final = "/research.txt"


class OfflineSearch:
    """Replace Tavily at its client boundary; never initialize its SDK or credentials."""

    def __init__(self, *, api_key: str) -> None:
        if api_key != "offline-placeholder":
            raise RuntimeError("unexpected search initialization")

    def search(self, query: str, **kwargs: JsonValue) -> str:
        if query != "What is langgraph?" or kwargs != {
            "max_results": 5,
            "include_raw_content": False,
            "topic": "general",
        }:
            raise RuntimeError("unexpected search arguments")
        return FACT


class ResearchModel(BaseChatModel):
    """Choose each step from actual tool messages; no shared response iterator."""

    @property
    def _llm_type(self) -> str:
        return "substituted-research-offline"

    def bind_tools(
        self,
        tools: Sequence[dict[str, JsonValue] | type | Callable[..., JsonValue] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: JsonValue,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        names = {tool.name for tool in tools if isinstance(tool, BaseTool)}
        if not {"internet_search", "write_file", "read_file"} <= names:
            raise RuntimeError("missing research tools")
        return self

    # BaseChatModel extension signature; callbacks/stop are owned by upstream.
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: JsonValue,
    ) -> ChatResult:
        last = messages[-1]
        name, args = "internet_search", {"query": "What is langgraph?"}
        call_id = "search-call"
        if isinstance(last, ToolMessage):
            match last.name:
                case "internet_search":
                    name, args = "write_file", {"file_path": FILE, "content": last.content}
                    call_id = "write-call"
                case "write_file":
                    if last.status == "error":
                        raise RuntimeError("state write failed")
                    name, args = "read_file", {"file_path": FILE}
                    call_id = "read-call"
                case "read_file":
                    return ChatResult(
                        generations=[
                            ChatGeneration(
                                message=AIMessage(content=last.content, id="research-answer")
                            )
                        ]
                    )
                case _:
                    raise RuntimeError("unexpected tool response")
        reply = AIMessage(
            content="",
            id=call_id,
            tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
        )
        return ChatResult(generations=[ChatGeneration(message=reply)])
