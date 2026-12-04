"""Distinguish saver-visible runtime configuration from serialized checkpoints."""

from __future__ import annotations

import base64
from contextlib import nullcontext
import json
from unittest.mock import MagicMock

import pytest

from tests.runtime_context_support import Dependencies, RecordingSaver, Scenario


@pytest.mark.parametrize("hosted", [False, True])
async def test_saver_receives_runtime_but_does_not_serialize_it(hosted: bool) -> None:
    # Given the same real graph and a recorder delegating storage to InMemorySaver.
    scenario = Scenario("classic", "invoke", False)
    saver = RecordingSaver()
    scenario.graph.checkpointer = saver
    dependency = Dependencies(lambda value: value * 7)
    # When run directly or through the adapter.
    if hosted:
        status, _ = await scenario.run(lambda ctx: dependency)
        assert status == 200
    else:
        scenario.graph.invoke(
            {"value": 3}, {"configurable": {"thread_id": "owned"}}, context=dependency
        )
    # Then both saver entrypoints receive the exact dependency, but stored bytes do not.
    for runtimes in saver.received.values():
        assert runtimes
        assert all(runtime.context is dependency for runtime in runtimes)
    assert saver.storage and saver.blobs and saver.writes
    assert dependency.secret not in repr((saver.storage, saver.blobs, saver.writes))


async def test_postgres_saver_serialized_parameters_exclude_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = pytest.importorskip("langgraph.checkpoint.postgres")
    from psycopg.types.json import Jsonb, JsonbDumper

    cursor = MagicMock()
    cursor.fetchone.return_value = None
    saver = postgres.PostgresSaver(MagicMock())
    monkeypatch.setattr(saver, "_cursor", lambda **kwargs: nullcontext(cursor))
    scenario = Scenario("classic", "invoke", False)
    scenario.graph.checkpointer = saver
    dependency = Dependencies(lambda value: value * 7)

    status, body = await scenario.run(lambda ctx: dependency)

    assert status == 200
    assert json.loads(body)["output"] == {"value": 21}
    assert scenario.seen == [dependency]
    serialized: list[bytes] = []
    for call in cursor.execute.call_args_list:
        for value in call.args[1]:
            if isinstance(value, Jsonb):
                payload = JsonbDumper(Jsonb).dump(value)
                assert payload is not None
                serialized.append(bytes(payload))
    for call in cursor.executemany.call_args_list:
        serialized.extend(
            value for row in call.args[1] for value in row if isinstance(value, bytes)
        )
    assert any(b'"channel_values"' in value for value in serialized)
    assert all(dependency.secret.encode() not in value for value in serialized)


async def test_cosmos_saver_serialized_documents_exclude_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cosmos = pytest.importorskip("langgraph_checkpoint_cosmosdb.cosmosdbSaver")
    client = MagicMock()
    monkeypatch.setattr(cosmos, "CosmosClient", lambda *args, **kwargs: client)
    monkeypatch.setenv("COSMOSDB_ENDPOINT", "https://example.invalid")
    monkeypatch.setenv("COSMOSDB_KEY", "test-only-not-a-credential")
    saver = cosmos.CosmosDBSaver("test", "checkpoints")
    saver.container.query_items.return_value = []
    scenario = Scenario("classic", "invoke", False)
    scenario.graph.checkpointer = saver
    dependency = Dependencies(lambda value: value * 7)

    status, body = await scenario.run(lambda ctx: dependency)

    assert status == 200
    assert json.loads(body)["output"] == {"value": 21}
    assert scenario.seen == [dependency]
    documents = [
        call.args[0]
        for method in (saver.container.create_item, saver.container.upsert_item)
        for call in method.call_args_list
    ]
    assert any("checkpoint" in document for document in documents)
    assert any("value" in document for document in documents)
    for document in documents:
        assert dependency.secret not in json.dumps(document)
        for field in ("checkpoint", "value"):
            if field in document:
                assert dependency.secret.encode() not in base64.b64decode(document[field])
        if "metadata" in document:
            assert dependency.secret.encode() not in base64.b64decode(document["metadata"][1])
