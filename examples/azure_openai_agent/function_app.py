"""Azure OpenAI agent app - Azure Functions entry point.

Registers three graphs that share one model setup (``model_config.py``):

* ``azure_openai_agent`` - stateless chat agent (``graph.py``)
* ``conversation_agent`` - same agent plus a checkpointer (``conversation_graph.py``)
* ``tool_calling_agent`` - agent -> tools loop, plus the optional OpenAPI bridge
  (``tool_graph.py`` / ``tools.py``)

Run from this directory:
    func start
"""

from conversation_graph import compiled_graph as conversation_graph
from graph import compiled_graph
from tool_graph import compiled_graph as tool_graph

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.openapi import register_with_openapi

# Default auth_level is AuthLevel.FUNCTION - deployed endpoints require a
# function key (`?code=<FUNCTION_KEY>` or the `x-functions-key` header).
langgraph_app = LangGraphApp()
langgraph_app.register(
    graph=compiled_graph,
    name="azure_openai_agent",
    description="A concise Azure cloud assistant backed by an Azure OpenAI chat deployment",
)
langgraph_app.register(
    graph=conversation_graph,
    name="conversation_agent",
    description=(
        "A stateful Azure cloud assistant that remembers a thread's prior turns via a checkpointer"
    ),
)
langgraph_app.register(
    graph=tool_graph,
    name="tool_calling_agent",
    description="An Azure OpenAI agent that calls tools (order lookup, weather) in a ToolNode loop",
)

try:
    count = register_with_openapi(langgraph_app)
except ImportError:
    count = 0
else:
    print(f"[azure_openai_agent] forwarded {count} route(s) to azure-functions-openapi-python")

app = langgraph_app.function_app
