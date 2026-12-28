# Event Contract v1 Publisher Wiring

External components publish canonical namespaced events to the OBEOS Event API endpoint configured by `OBEOS_EVENT_URL`.

Recommended local value: `http://127.0.0.1:8000/events/v1/publish`.

Publisher failure is intentionally non-fatal. Components remain local-first and continue their primary function when OBEOS is unavailable.

Currently wired publishers:

- MaxPayne: health snapshot, aggregate, and system health state events.
- Nightwatch: shift and task mutation events.
- 3000: snapshot and motion detection events.

The OBEOS ingestion bridge validates the v1 envelope, preserves it under `obeos_event_v1`, and maps it to a legacy-compatible internal event type for existing EventStore and Thoughtglass consumers during migration.

## What runs the Event API

It starts by itself, on 127.0.0.1 only, and on both systems it is the same code (`blackfong_ecosystem/event_api_service.py`).

| | Windows | Linux install |
|---|---|---|
| Run by | the hub, which the **OBEOS Hub** task starts at logon | `obeos-event-api.service`, at boot, as the user `obeos` |
| `OBEOS_EVENT_URL` | a user variable, set by `tools\hub_server.ps1 -Install` | filled in by the `3000` command (`/usr/local/bin/3000`) |
| Log | `data\logs\hud.err.log` | `journalctl -u obeos-event-api` |

- Only one runs. A second one waits and takes over within 15 seconds if the first ends.
- If another program has port 8000, the hub carries on and the Event API starts once the port is free. `earthglass serve` uses 8000 by default, so give it another port.
- It answers only to the names `127.0.0.1` and `localhost`, so that a web page cannot read the event log through a domain of its own.
- `BLACKFONG_EVENT_API_ENABLED=false` keeps the hub from running it. The cloud setup uses that, because a container of its own runs it there.
- On Windows the variable is also seen by MaxPayne and Nightwatch, so from then on their events reach the event log too. The log is append-only.

## 3000

`3000 watch` and `3000 snapshot` send events, `3000 publish-test` sends one synthetic event. Nothing in OBEOS starts the camera: `obeos_ecosystem.toml` has `autostart = false, approval_required = true`.

When OBEOS is down, 3000 works as usual and `3000 health` still passes. Its events wait in `~/.project3000/event-delivery.sqlite3` and are sent the next time `3000 watch` runs. `publish-test` does not wait: it exits 1. Set `OBEOS_EVENT_URL` to nothing to send no events.

3000 keeps its pictures in a `data` folder inside the folder it is run from.

## Current delivery boundary

The EventStore is the durable source used by `/events/query` and Thoughtglass. The v1 outbox records the EventStore write and retries insertion into the separate SQLite `event_queue` compatibility ledger. No production worker currently calls `dequeue`, `ack`, or `nack` on that ledger. Therefore a queue row in `pending` means it has not been acknowledged by a queue consumer; it does not mean a separate downstream consumer has processed it. Do not report queue insertion as end-to-end delivery.

The existing path provides durable persistence and query visibility, plus idempotent outbox-to-ledger insertion. A production queue consumer, retry ownership, and consumer health are not part of the current supported contract. Keep the ledger for legacy status compatibility until its clients and removal/replacement path are reviewed. The end-to-end acceptance trace must verify the EventStore query result and Thoughtglass visibility separately from queue status.

## Verified persistence and visibility trace

An isolated Nightwatch event was posted to `/events/v1/publish`, read back from `/events/query` by `source=nightwatch` and `correlation_id`, and reindexed into the Thoughtglass/Memory Chamber event document. The canonical envelope and component payload were preserved. The outbox reported its ledger insertion as delivered (`pending=0`), while the corresponding queue item correctly remained `pending` because no queue worker acknowledged it. This verifies the supported persistence/query path; it does not claim queue-consumer delivery. `tests/test_event_outbox.py::test_v1_api_event_is_queryable_and_visible_in_thoughtglass` keeps this trace covered.

MaxPayne and Nightwatch retain their own queryable source names in the compatibility event record. The `3000` alias continues to map to the established `project3000` source.
