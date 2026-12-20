from blackfong_ecosystem.contracts.event_v1 import EventEnvelope
from blackfong_ecosystem.event_api import create_app
from blackfong_ecosystem.event_ingestion import EventV1Ingestor
from blackfong_ecosystem.event_queue import EventQueue
from blackfong_ecosystem.memory_chamber import MemoryChamberService
from blackfong_ecosystem.storage import EventStore, NullVectorStore
import pytest


def build(root):
    ingestor = EventV1Ingestor(
        EventStore(root / "events.db"), EventQueue(root / "queue.db")
    )
    ingestor.init_db()
    return ingestor


def test_duplicate_is_one_event_and_one_queue_item(tmp_path):
    service = build(tmp_path)
    envelope = EventEnvelope(
        event_type="earthglass.observations.updated",
        source="earthglass",
        payload={"count": 1},
    )
    first = service.ingest(envelope)
    second = service.ingest(envelope)
    assert first.legacy_event.id == second.legacy_event.id
    assert first.queue_id == second.queue_id
    assert len(service.event_store.list_events(limit=20)) == 1
    assert service.event_queue.dequeue(20) == [first.legacy_event.id]


def test_delivery_recovers_after_restart(tmp_path, monkeypatch):
    service = build(tmp_path)
    original = service.event_queue.enqueue_once
    monkeypatch.setattr(
        service.event_queue,
        "enqueue_once",
        lambda _: (_ for _ in ()).throw(OSError("offline")),
    )
    envelope = EventEnvelope(
        event_type="earthglass.observations.updated", source="earthglass", payload={}
    )
    first = service.ingest(envelope)
    assert first.queue_id is None
    assert service._outbox.status()["pending"] == 1
    restarted = build(tmp_path)
    second = restarted.ingest(envelope)
    assert first.legacy_event.id == second.legacy_event.id
    assert restarted._outbox.status()["pending"] == 0


def test_external_v1_publishers_keep_queryable_legacy_sources():
    assert EventV1Ingestor._legacy_source("maxpayne") == "maxpayne"
    assert EventV1Ingestor._legacy_source("nightwatch") == "nightwatch"


def test_id_reuse_with_different_payload_rejected(tmp_path):
    service = build(tmp_path)
    first = EventEnvelope(
        event_type="earthglass.observations.updated", source="earthglass", payload={}
    )
    service.ingest(first)
    conflicting = {**first.to_dict(), "payload": {"changed": True}}
    with pytest.raises(ValueError, match="different contents"):
        service.ingest(conflicting)


def test_v1_api_event_is_queryable_and_visible_in_thoughtglass(tmp_path):
    store = EventStore(tmp_path / "events.db")
    queue = EventQueue(tmp_path / "queue.db")
    app = create_app(store=store, queue=queue)
    delivery = app.extensions["event_delivery"]
    chamber = None
    try:
        envelope = EventEnvelope(
            event_type="nightwatch.task.created",
            source="nightwatch",
            payload={"task_id": "trace-1", "title": "End-to-end contract trace"},
            correlation_id="event-contract-trace-1",
        )
        response = app.test_client().post("/events/v1/publish", json=envelope.to_dict())
        assert response.status_code == 201
        ingested = response.get_json()
        assert ingested["success"] is True
        assert ingested["legacy_event_type"] == "operator_action_result"

        query = app.test_client().get(
            "/events/query",
            query_string={"source": "nightwatch", "correlation_id": "event-contract-trace-1"},
        ).get_json()
        assert query["count"] == 1
        persisted = query["events"][0]
        assert persisted["payload"]["obeos_event_v1"] == envelope.to_dict()
        assert persisted["payload"]["component_payload"]["task_id"] == "trace-1"

        # The outbox considers insertion to the compatibility ledger delivered;
        # the queue item itself remains unacknowledged without a worker.
        assert delivery._outbox.status() == {"total": 1, "pending": 0}
        assert queue.get_status(ingested["legacy_event_id"]) == "pending"

        chamber = MemoryChamberService(
            event_store=store,
            vector_store=NullVectorStore(),
            workspace_root=tmp_path,
            start_watch=False,
        )
        reindex = chamber.request_reindex(reason="event-contract-trace", background=False)
        assert reindex["status"] == "ok"
        document = chamber.document(f"event:{ingested['legacy_event_id']}")
        assert document["status"] == "ok"
        assert "End-to-end contract trace" in document["document"]["content"]
    finally:
        if chamber is not None:
            chamber.shutdown()
        delivery.stop_delivery()
