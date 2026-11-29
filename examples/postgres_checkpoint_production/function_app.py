from __future__ import annotations

import os

from psycopg import OperationalError
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from graph import build_graph

import azure.functions as func

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.checkpointers.postgres import create_postgres_checkpointer

_CONN_STRING = os.environ.get("LANGGRAPH_POSTGRES_CONNECTION_STRING")
if _CONN_STRING is None or not _CONN_STRING.strip():
    raise RuntimeError(
        "LANGGRAPH_POSTGRES_CONNECTION_STRING is not set or is empty. Set it to a "
        "psycopg-compatible connection string in local.settings.json (local) or in the "
        "Function App settings (Azure); see README.md in this example."
    )
_RUN_SETUP = os.environ.get("LANGGRAPH_POSTGRES_SETUP", "true").lower() == "true"

try:
    _OPTIONS = conninfo_to_dict(_CONN_STRING.strip()).get("options", "")
    checkpointer = create_postgres_checkpointer(
        make_conninfo(
            _CONN_STRING.strip(),
            connect_timeout=3,
            options=f"{_OPTIONS} -c statement_timeout=3000".strip(),
        ),
        setup=_RUN_SETUP,
    )
except OperationalError:
    raise RuntimeError(
        "Postgres startup failed. Check LANGGRAPH_POSTGRES_CONNECTION_STRING, "
        "the database endpoint, firewall and credentials."
    ) from None
compiled_graph = build_graph().compile(checkpointer=checkpointer)

langgraph_app = LangGraphApp(
    platform_compat=True,
    auth_level=func.AuthLevel.FUNCTION,
    # Explicitly protect health endpoint in production; defaults to ANONYMOUS
    health_auth_level=func.AuthLevel.FUNCTION,
)
langgraph_app.register(
    graph=compiled_graph,
    name="postgres_agent",
    description="Echo agent persisted with the bundled Postgres checkpointer DX helper.",
)

app = langgraph_app.function_app
