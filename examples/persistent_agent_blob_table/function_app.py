from __future__ import annotations

import os

from azure.core.exceptions import AzureError
from azure.data.tables import TableClient
from azure.storage.blob import ContainerClient
from graph import build_graph

import azure.functions as func

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver
from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore

_CONN = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "")
if not _CONN.strip():
    raise RuntimeError(
        "AZURE_STORAGE_CONNECTION_STRING is not set or is empty. "
        "Set it in local.settings.json (local) or Function App settings (Azure)."
    )
_BLOB_CONTAINER = os.environ.get("LANGGRAPH_BLOB_CONTAINER", "langgraph-checkpoints")
_THREADS_TABLE = os.environ.get("LANGGRAPH_THREADS_TABLE", "langgraphthreads")

container = ContainerClient.from_connection_string(
    _CONN, _BLOB_CONTAINER, connection_timeout=3, read_timeout=3, retry_total=0
)
try:
    if not container.exists():
        container.create_container()
except AzureError:
    raise RuntimeError(
        "Azure Blob Storage startup failed. Check AZURE_STORAGE_CONNECTION_STRING, "
        "the endpoint, firewall and container permissions."
    ) from None

checkpointer = AzureBlobCheckpointSaver(container_client=container)
thread_store = AzureTableThreadStore.from_table_client(
    table_client=TableClient.from_connection_string(
        _CONN, _THREADS_TABLE, connection_timeout=3, read_timeout=3, retry_total=0
    ),
)

compiled_graph = build_graph().compile(checkpointer=checkpointer)

langgraph_app = LangGraphApp(
    platform_compat=True,
    # Local dev opt-in to ANONYMOUS — emits an unconditional UserWarning.
    # Production: drop this kwarg to use the FUNCTION default; set
    # `health_auth_level=func.AuthLevel.FUNCTION` too if you want to protect /health.
    auth_level=func.AuthLevel.ANONYMOUS,
)
langgraph_app.thread_store = thread_store
langgraph_app.register(
    graph=compiled_graph,
    name="persistent_agent",
    description="Echo agent persisted with Azure Blob checkpoints + Azure Table threads.",
)

app = langgraph_app.function_app
