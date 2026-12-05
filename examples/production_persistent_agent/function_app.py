"""Deploy the production persistent Azure OpenAI agent as Azure Functions.

Wiring responsibilities live **here**, not in ``graph.py``:

* Build an Azure Blob ``ContainerClient`` — Managed Identity
  (``DefaultAzureCredential``) in production, connection string (Azurite) for
  local dev — using the same partial-config guard as
  the README's Managed Identity section.
* (Settings variant) ``LANGGRAPH_CHECKPOINT_BACKEND=sqlite|postgres|cosmos`` swaps the
  checkpointer via ``checkpoint_backends.py``; Blob remains the default.
* Wrap it in ``AzureBlobCheckpointSaver`` so graph state is durable and
  Azure-native.
* Compile the graph *with* that checkpointer and register it.
* Wire a distributed ``AzureBlobLeaseThreadLock`` (reusing the same container)
  so the native endpoints coordinate per-``thread_id`` writes across Function
  instances — on by default, opt out with ``LANGGRAPH_ENABLE_DISTRIBUTED_LOCK``.

The native invoke/stream/state endpoints alone deliver persistent per-``thread_id``
state — no Platform layer required. Platform compatibility (``platform_compat``
and ``AzureTableThreadStore``) is an **optional** add-on, toggled by
``LANGGRAPH_ENABLE_PLATFORM``, for teams that also want SDK-compatible
thread/run/assistant endpoints.
"""

from __future__ import annotations

from importlib.metadata import version
import json
import logging
import os
import platform
import re
from typing import TYPE_CHECKING, Final
import uuid

import azure.functions as func
from checkpoint_backends import build_checkpointer
from graph import build_graph

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver
from azure_functions_langgraph.locks import ThreadLock

if TYPE_CHECKING:
    from azure.storage.blob import ContainerClient

logger = logging.getLogger(__name__)

_TRUTHY = {"1", "true", "yes", "on"}

# Checkpointer backend variant: blob (default) | sqlite | postgres | cosmos.
# Only the checkpointer changes; see checkpoint_backends.py and the README.
_BACKEND = os.environ.get("LANGGRAPH_CHECKPOINT_BACKEND", "blob").strip().lower() or "blob"

_LOCK_DECLARATION = os.environ.get("AZFUNC_LANGGRAPH_LOCK_BACKEND", "").strip().lower()

_BLOB_CONTAINER = os.environ.get("LANGGRAPH_BLOB_CONTAINER", "langgraph-checkpoints")

_BLOB_ACCOUNT_URL = os.environ.get("AZURE_STORAGE_BLOB_ACCOUNT_URL", "").strip()
_CONN_STRING = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()

# Optional Platform-compatibility layer (SDK-compatible thread/run/assistant
# endpoints). Native persistence works WITHOUT this — see the README.
_ENABLE_PLATFORM = os.environ.get("LANGGRAPH_ENABLE_PLATFORM", "false").strip().lower() in _TRUTHY

# Distributed thread locking (v0.6+). This example is named *production* and its
# README promises memory that survives **scale-out**, so it wires a distributed
# ``AzureBlobLeaseThreadLock`` by default: the native invoke/stream endpoints
# then coordinate per-``thread_id`` writes across Function instances instead of
# relying on the in-process default (which cannot protect the single-writer Blob
# checkpointer across instances). The lock reuses the SAME checkpoint container
# — its marker blobs live under the lock's own ``thread-locks/`` prefix — so no
# extra infrastructure is required. Set LANGGRAPH_ENABLE_DISTRIBUTED_LOCK=false to
# fall back to the in-process lock for single-instance/local runs.
_ENABLE_DISTRIBUTED_LOCK = (
    os.environ.get("LANGGRAPH_ENABLE_DISTRIBUTED_LOCK", "true").strip().lower() in _TRUTHY
)
_TABLE_ENDPOINT = os.environ.get("AZURE_TABLE_ENDPOINT", "").strip()
_THREADS_TABLE = os.environ.get("LANGGRAPH_THREADS_TABLE", "langgraphthreads")


def _build_container_client() -> ContainerClient:
    """Return a Blob ``ContainerClient`` for checkpoint persistence.

    Managed Identity when ``AZURE_STORAGE_BLOB_ACCOUNT_URL`` is set (production),
    otherwise a connection string (Azurite / local dev).
    """
    # Imported here so the sqlite/postgres/cosmos variants do not need azure-storage-blob.
    from azure.storage.blob import ContainerClient

    if _BLOB_ACCOUNT_URL:
        # SECURITY: a Managed Identity account URL is present, so never silently
        # fall back to a connection-string secret — that would mask a broken MI
        # rollout and quietly re-enable secret-based auth.
        from azure.identity import DefaultAzureCredential

        return ContainerClient(
            account_url=_BLOB_ACCOUNT_URL,
            container_name=_BLOB_CONTAINER,
            credential=DefaultAzureCredential(),
        )

    if not _CONN_STRING:
        raise RuntimeError(
            "Set AZURE_STORAGE_BLOB_ACCOUNT_URL for Managed Identity, or "
            "AZURE_STORAGE_CONNECTION_STRING for Azurite/local dev. "
            "Set it in local.settings.json (local) or Function App settings (Azure)."
        )

    return ContainerClient.from_connection_string(_CONN_STRING, _BLOB_CONTAINER)


# LANGGRAPH_AUTO_CREATE_STORAGE bootstraps the checkpoint container at cold
# start. Convenient for Azurite/local dev; in production pre-create the
# container instead and leave this unset (see README).
_AUTO_CREATE_STORAGE = (
    os.environ.get("LANGGRAPH_AUTO_CREATE_STORAGE", "false").strip().lower() in _TRUTHY
)

# SECURITY: reject partial Managed Identity config. Falling back to the
# connection string when only one of the two MI endpoints is set would mask a
# broken production MI rollout and quietly re-enable secret-based auth.
if _ENABLE_PLATFORM and _BACKEND == "blob" and bool(_BLOB_ACCOUNT_URL) != bool(_TABLE_ENDPOINT):
    raise RuntimeError(
        "Partial Managed Identity configuration: set BOTH "
        "AZURE_STORAGE_BLOB_ACCOUNT_URL and AZURE_TABLE_ENDPOINT to use "
        "Managed Identity, or unset both and use "
        "AZURE_STORAGE_CONNECTION_STRING for Azurite/local dev. "
        "Set them in local.settings.json (local) or Function App settings (Azure)."
    )


container_client: ContainerClient | None = None
if _BACKEND == "blob":
    from azure.core.exceptions import AzureError

    container_client = _build_container_client()
    if _AUTO_CREATE_STORAGE:
        try:
            if not container_client.exists(connection_timeout=3, read_timeout=3, retry_total=0):
                container_client.create_container(
                    connection_timeout=3, read_timeout=3, retry_total=0
                )
        except AzureError:
            raise RuntimeError(
                "Azure Blob Storage failed to verify or create the checkpoint container at "
                "cold start. Pre-create the container and unset LANGGRAPH_AUTO_CREATE_STORAGE, "
                "or check Managed Identity RBAC propagation (Storage Blob Data Contributor)."
            ) from None
    checkpointer = AzureBlobCheckpointSaver(container_client=container_client)
else:
    checkpointer = build_checkpointer(_BACKEND)

# Compile the SAME graph definition WITH durable persistence attached.
compiled_graph = build_graph().compile(checkpointer=checkpointer)

# Build the distributed thread lock (reusing the checkpoint container) before
# constructing the app, so native endpoints coordinate writes across instances.
thread_lock: ThreadLock | None = None
# The Blob lease lock needs the Blob container, so it applies to the blob backend only.
if _ENABLE_DISTRIBUTED_LOCK and container_client is not None:
    from azure_functions_langgraph.locks import AzureBlobLeaseThreadLock

    # The container already exists (pre-created in prod, or bootstrapped above via
    # LANGGRAPH_AUTO_CREATE_STORAGE); AzureBlobLeaseThreadLock never creates it.
    thread_lock = AzureBlobLeaseThreadLock(container_client=container_client)
elif container_client is None and _LOCK_DECLARATION != "inprocess":
    # FAIL CLOSED: sqlite/postgres/cosmos persistence alone is NOT scale-out safety, and the
    # Blob lease lock is unavailable here, so the app would silently use the in-process lock.
    # Require the explicit single-instance declaration the adapter's topology check understands.
    raise RuntimeError(
        f"LANGGRAPH_CHECKPOINT_BACKEND={_BACKEND} has no distributed thread lock, so writes to "
        "one thread_id are only serialized inside a single process. For local or "
        "single-instance use set AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess (this also makes the "
        "adapter reject any multi-instance declaration); for scale-out use the blob backend."
    )

langgraph_app = LangGraphApp(
    platform_compat=_ENABLE_PLATFORM,
    auth_level=func.AuthLevel.FUNCTION,
    health_auth_level=func.AuthLevel.ANONYMOUS,
    health_details_auth_level=func.AuthLevel.FUNCTION,
    # Distributed per-thread lock (None -> in-process default when disabled).
    thread_lock=thread_lock,
)

# Optional Platform layer: attach an Azure Table thread store so the
# SDK-compatible run/thread endpoints have durable metadata + run locking.
if _ENABLE_PLATFORM:
    from azure.data.tables import TableClient

    from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore

    if _TABLE_ENDPOINT:
        from azure.identity import DefaultAzureCredential

        table_client = TableClient(
            endpoint=_TABLE_ENDPOINT,
            table_name=_THREADS_TABLE,
            credential=DefaultAzureCredential(),
        )
    elif _CONN_STRING:
        table_client = TableClient.from_connection_string(_CONN_STRING, _THREADS_TABLE)
    else:
        raise RuntimeError(
            "LANGGRAPH_ENABLE_PLATFORM=true requires AZURE_TABLE_ENDPOINT "
            "(Managed Identity) or AZURE_STORAGE_CONNECTION_STRING (Azurite). "
            "Set it in local.settings.json (local) or Function App settings (Azure)."
        )

    if _AUTO_CREATE_STORAGE:
        from azure.core.exceptions import AzureError, ResourceExistsError

        try:
            table_client.create_table(connection_timeout=3, read_timeout=3, retry_total=0)
        except ResourceExistsError:
            pass
        except AzureError:  # transient cold-start tolerance
            logger.warning(
                "Azure Table Storage create skipped at cold start (table=%s). "
                "Check the endpoint, firewall and permissions; first real operation may fail.",
                _THREADS_TABLE,
            )

    langgraph_app.thread_store = AzureTableThreadStore.from_table_client(table_client=table_client)

langgraph_app.register(
    graph=compiled_graph,
    name="production_persistent_agent",
    description=(
        "Production Azure OpenAI chat agent with durable per-thread memory via "
        "an Azure Blob checkpointer, wired with Managed Identity in production "
        "and a connection-string fallback for local Azurite dev."
    ),
)

app = langgraph_app.function_app
_PROCESS_TOKEN: Final = uuid.uuid4().hex


@app.route(route="reference/runtime", methods=["GET", "POST"], auth_level=func.AuthLevel.FUNCTION)
def reference_runtime(req: func.HttpRequest) -> func.HttpResponse:
    """Keep process-correlated checkpoint probes behind the runtime route's function key."""
    thread = req.params.get("restart_thread")
    if thread is not None:
        if (
            not re.fullmatch(r"restart-[a-f0-9]{32}", thread)
            or os.environ.get("AGENT_MODEL_MODE") != "fake"
        ):
            return func.HttpResponse(status_code=400)
        from langchain_core.messages import messages_to_dict
        from langchain_core.runnables import RunnableConfig

        config: RunnableConfig = {"configurable": {"thread_id": thread}}
        if req.method == "POST":
            compiled_graph.invoke(
                {"messages": [{"role": "human", "content": "before"}]}, config=config
            )
        snapshot = compiled_graph.get_state(config)
        return func.HttpResponse(
            json.dumps(
                {
                    "process_token": _PROCESS_TOKEN,
                    "values": {"messages": messages_to_dict(snapshot.values.get("messages", []))},
                }
            ),
            mimetype="application/json",
            headers={"Cache-Control": "no-store"},
        )
    versions = {
        "python": platform.python_version(),
        "adapter": version("azure-functions-langgraph"),
        "functions": version("azure-functions"),
        "langgraph": version("langgraph"),
        "langchain_core": version("langchain-core"),
    }
    if _BACKEND == "blob":  # Blob payload is the Azure-verified contract; keep it exact.
        versions["blob"] = version("azure-storage-blob")
        versions["identity"] = version("azure-identity")
    versions["process_token"] = _PROCESS_TOKEN
    return func.HttpResponse(
        json.dumps(versions),
        mimetype="application/json",
        headers={"Cache-Control": "no-store"},
    )
