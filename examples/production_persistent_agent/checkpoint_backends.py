"""Non-Blob checkpointer variants, selected by ``LANGGRAPH_CHECKPOINT_BACKEND``.

``function_app.py`` keeps the Azure Blob checkpointer as the default. Setting
``LANGGRAPH_CHECKPOINT_BACKEND`` to ``sqlite``, ``postgres`` or ``cosmos`` swaps
only the checkpointer; the graph, auth and routes stay identical. Each variant
uses the package's bundled factory (install the matching extra).
"""

from __future__ import annotations

import os
from typing import Any

BACKENDS = ("blob", "sqlite", "postgres", "cosmos")


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise RuntimeError(
            f"{name} is not set or is empty. "
            "Set it in local.settings.json (local) or Function App settings (Azure)."
        )
    return value.strip()


def build_checkpointer(backend: str) -> Any:
    """Return the checkpointer for a non-Blob ``backend`` (reads its own settings)."""
    match backend:
        case "sqlite":
            from azure_functions_langgraph.checkpointers.sqlite import create_sqlite_checkpointer

            # Local development / single instance only: SQLite is not shared across instances.
            return create_sqlite_checkpointer(
                os.environ.get("LANGGRAPH_SQLITE_PATH", "langgraph_checkpoints.sqlite"),
                setup=os.environ.get("LANGGRAPH_SQLITE_SETUP", "true").lower() == "true",
            )
        case "postgres":
            from psycopg import OperationalError
            from psycopg.conninfo import make_conninfo

            from azure_functions_langgraph.checkpointers.postgres import (
                create_postgres_checkpointer,
            )

            conn = _required("LANGGRAPH_POSTGRES_CONNECTION_STRING")
            try:
                return create_postgres_checkpointer(
                    make_conninfo(conn, connect_timeout=3),
                    setup=os.environ.get("LANGGRAPH_POSTGRES_SETUP", "true").lower() == "true",
                )
            except OperationalError:
                raise RuntimeError(
                    "Postgres startup failed. Check LANGGRAPH_POSTGRES_CONNECTION_STRING, "
                    "the database endpoint, firewall and credentials."
                ) from None
        case "cosmos":
            from azure_functions_langgraph.checkpointers.cosmos import create_cosmos_checkpointer

            return create_cosmos_checkpointer(
                endpoint=_required("AZURE_COSMOS_ENDPOINT"),
                key=_required("COSMOS_KEY"),
                database_name=os.environ.get("LANGGRAPH_COSMOS_DATABASE", "langgraph"),
                container_name=os.environ.get("LANGGRAPH_COSMOS_CONTAINER", "checkpoints"),
            )
        case _:
            raise RuntimeError(
                f"Unsupported LANGGRAPH_CHECKPOINT_BACKEND={backend!r}; expected one of "
                f"{', '.join(BACKENDS)}."
            )
