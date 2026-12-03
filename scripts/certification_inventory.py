"""Print installed wheel content identity and resolved versions, never credentials."""

from __future__ import annotations

import hashlib
from importlib.metadata import distribution, distributions
import json
from pathlib import Path
import platform

import azure_functions_langgraph


def inventory() -> str:
    adapter = distribution("azure-functions-langgraph")
    wheel = adapter.read_text("WHEEL")
    record = adapter.read_text("RECORD")
    module = Path(azure_functions_langgraph.__file__).resolve()
    if wheel is None or record is None or "site-packages" not in module.parts:
        raise RuntimeError("certification requires an installed adapter wheel, not source")
    return (
        json.dumps(
            {
                "distribution": "azure-functions-langgraph",
                "version": adapter.version,
                "wheel_metadata": wheel,
                "record_sha256": hashlib.sha256(record.encode()).hexdigest(),
                "module": str(module),
                "python": platform.python_version(),
                "versions": {dist.metadata["Name"]: dist.version for dist in distributions()},
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    print(inventory(), end="")
