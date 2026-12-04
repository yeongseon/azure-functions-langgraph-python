"""State-aware tool-call fixture, like CalculatorModel; substitutes the provider only."""

from collections.abc import Callable, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from pydantic import JsonValue


class WeatherModel(BaseChatModel):
    """Stateless fake: a tool call, then the actual result; no shared response iterator."""

    @property
    def _llm_type(self) -> str:
        return "substituted-weather-offline"

    def bind_tools(
        self,
        tools: Sequence[dict[str, JsonValue] | type | Callable[..., JsonValue] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: JsonValue,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        tool = tools[0] if len(tools) == 1 else None
        if not isinstance(tool, BaseTool) or tool.name != "get_weather":
            raise RuntimeError("unexpected upstream weather tools")
        return self

    # Signature is the BaseChatModel extension contract, not application parameter bloat.
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: JsonValue,
    ) -> ChatResult:
        last = messages[-1]
        match last:
            case ToolMessage():
                reply = AIMessage(content=last.content, id="weather-answer")
            case _:
                reply = (
                    AIMessage(content="Hello!", id="control-answer")
                    if last.content == "Say hello."
                    else AIMessage(
                        content="",
                        id="weather-call",
                        tool_calls=[
                            {
                                "name": "get_weather",
                                "args": {"city": "San Francisco"},
                                "id": "call-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                )
        return ChatResult(generations=[ChatGeneration(message=reply)])
