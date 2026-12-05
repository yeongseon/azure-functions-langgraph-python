"""Native-feature demo - Azure Functions entry point.

Registers two graphs: ``versioned_output_agent`` (opt-in ``version="v2"`` output)
and ``async_agent`` (``async def`` nodes served with ``async_mode=True``).

Run from this directory:
    func start
"""

from async_graph import compiled_graph as async_compiled_graph
from graph import compiled_graph

from azure_functions_langgraph import LangGraphApp

langgraph_app = LangGraphApp()
langgraph_app.register(
    graph=compiled_graph,
    name="versioned_output_agent",
    description="A counter agent demonstrating the optional version='v2' pass-through",
)
langgraph_app.register(
    graph=async_compiled_graph,
    name="async_agent",
    description="A deterministic agent served through the native async (ainvoke/astream) path",
    async_mode=True,
)

app = langgraph_app.function_app
