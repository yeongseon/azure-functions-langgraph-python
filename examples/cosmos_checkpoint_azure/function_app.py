from __future__ import annotations

import os

import azure.functions as func
from graph import build_graph

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.checkpointers.cosmos import create_cosmos_checkpointer


def required_setting(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise RuntimeError(
            f"{name} is not set or is empty. "
            "Set it in local.settings.json (local) or Function App settings (Azure)."
        )
    return value


checkpointer = create_cosmos_checkpointer(
    endpoint=required_setting("AZURE_COSMOS_ENDPOINT"),
    key=required_setting("COSMOS_KEY"),
    database_name=os.environ.get("LANGGRAPH_COSMOS_DATABASE", "langgraph"),
    container_name=os.environ.get("LANGGRAPH_COSMOS_CONTAINER", "checkpoints"),
)

compiled_graph = build_graph().compile(checkpointer=checkpointer)

langgraph_app = LangGraphApp(
    platform_compat=True,
    auth_level=func.AuthLevel.FUNCTION,
    # Explicitly protect health endpoint in production; defaults to ANONYMOUS
    health_auth_level=func.AuthLevel.FUNCTION,
)

langgraph_app.register(
    graph=compiled_graph,
    name="cosmos_agent",
    description=(
        "Echo agent persisted with Azure Cosmos DB checkpoint saver using key-based auth."
    ),
)

app = langgraph_app.function_app
