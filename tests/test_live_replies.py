from __future__ import annotations

import threading
import time

from tests.test_legion_dashboard import EchoLegionOrchestrator, build_dashboard, pair_client


def test_a_reply_can_be_read_while_it_is_written(tmp_path):
    written, go_on = threading.Event(), threading.Event()

    class Slow(EchoLegionOrchestrator):
        def process_input(self, user_input, modality, context=None):
            context["stream_callback"]("Hello ")
            context["stream_callback"]("there")
            written.set()
            assert go_on.wait(10)
            return super().process_input(user_input, modality, context)

    dashboard = build_dashboard(tmp_path)
    dashboard.orchestrator = Slow(dashboard.memory_service)
    client = dashboard.app.test_client()
    assert client.get("/api/request/r1/progress", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 401
    pair_client(client, dashboard)
    assert client.get("/api/request/r1/progress").status_code == 404

    asked = client.post("/api/chat", json={"message": "hi", "session_id": "s1", "transport": "legion"}).get_json()
    progress = lambda: client.get(f"/api/request/{asked['request_id']}/progress").get_json()
    assert written.wait(10)
    now = progress()
    assert (now["status"], now["partial_response"]) == ("pending", "Hello there")
    go_on.set()
    deadline = time.time() + 10
    while progress()["status"] == "pending" and time.time() < deadline:
        time.sleep(0.05)
    done = progress()
    assert (done["status"], done["partial_response"], done["model"]) == ("complete", "", "legion-test-model")
