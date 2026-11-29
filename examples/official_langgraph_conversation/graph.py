"""Local durable checkpoint wiring; no graph logic or Functions registration."""

import os

from azure.core.exceptions import AzureError, ResourceExistsError
from azure.storage.blob import ContainerClient
from upstream_graph import builder

from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver

connection = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "")
if not connection.strip():
    raise RuntimeError(
        "AZURE_STORAGE_CONNECTION_STRING is not set or is empty. "
        "Set it in local.settings.json (local) or Function App settings (Azure)."
    )
container = ContainerClient.from_connection_string(
    connection,
    os.environ.get("LANGGRAPH_BLOB_CONTAINER", "official-conversation"),
    connection_timeout=3,
    read_timeout=3,
    retry_total=0,
)
try:
    container.create_container()
except ResourceExistsError:
    pass
except AzureError:
    raise RuntimeError(
        "Azure Blob Storage startup failed. Check AZURE_STORAGE_CONNECTION_STRING, "
        "the endpoint, firewall and container permissions."
    ) from None
checkpointer = AzureBlobCheckpointSaver(container_client=container)
graph = builder.compile(checkpointer=checkpointer)
