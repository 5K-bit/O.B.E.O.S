# Event Contract v1 Publisher Wiring

External components publish canonical namespaced events to the OBEOS Event API endpoint configured by `OBEOS_EVENT_URL`.

Recommended local value: `http://127.0.0.1:8000/events/v1/publish`.

Publisher failure is intentionally non-fatal. Components remain local-first and continue their primary function when OBEOS is unavailable.

Currently wired publishers:

- MaxPayne: health snapshot, aggregate, and system health state events.
- Nightwatch: shift and task mutation events.
- 3000: snapshot and motion detection events.

The OBEOS ingestion bridge validates the v1 envelope, preserves it under `obeos_event_v1`, and maps it to a legacy-compatible internal event type for existing EventStore and Thoughtglass consumers during migration.

## Current delivery boundary

The EventStore is the durable source used by `/events/query` and Thoughtglass. The v1 outbox records the EventStore write and retries insertion into the separate SQLite `event_queue` compatibility ledger. No production worker currently calls `dequeue`, `ack`, or `nack` on that ledger. Therefore a queue row in `pending` means it has not been acknowledged by a queue consumer; it does not mean a separate downstream consumer has processed it. Do not report queue insertion as end-to-end delivery.

The existing path provides durable persistence and query visibility, plus idempotent outbox-to-ledger insertion. A production queue consumer, retry ownership, and consumer health are not part of the current supported contract. Keep the ledger for legacy status compatibility until its clients and removal/replacement path are reviewed. The end-to-end acceptance trace must verify the EventStore query result and Thoughtglass visibility separately from queue status.

## Verified persistence and visibility trace

An isolated Nightwatch event was posted to `/events/v1/publish`, read back from `/events/query` by `source=nightwatch` and `correlation_id`, and reindexed into the Thoughtglass/Memory Chamber event document. The canonical envelope and component payload were preserved. The outbox reported its ledger insertion as delivered (`pending=0`), while the corresponding queue item correctly remained `pending` because no queue worker acknowledged it. This verifies the supported persistence/query path; it does not claim queue-consumer delivery. `tests/test_event_outbox.py::test_v1_api_event_is_queryable_and_visible_in_thoughtglass` keeps this trace covered.

MaxPayne and Nightwatch retain their own queryable source names in the compatibility event record. The `3000` alias continues to map to the established `project3000` source.
