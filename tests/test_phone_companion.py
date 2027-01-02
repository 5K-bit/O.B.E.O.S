from __future__ import annotations

import base64
import gzip
import io
import json
import sys
import threading
import time

import pytest

from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent
from blackfong_ecosystem.cancellation import CancellationToken, RequestCancelled, cancellation_scope, raise_if_cancelled
from blackfong_ecosystem.daise.reasoning_pipeline import process_request_v1
from blackfong_ecosystem.file_scope_service import FileScopeService
from blackfong_ecosystem.file_workflow import FileWorkflowService
from blackfong_ecosystem.phone_companion import DEFAULT_QUICK_ACTIONS, MAX_DIFF_LINES, quick_actions
from blackfong_ecosystem.private_files import is_private_file
from tests.test_legion_dashboard import EchoLegionOrchestrator, build_dashboard, build_memory, pair_client
from tests.test_photos_and_ratings import hub, picture  # noqa: F401 - hub is a fixture

OUTSIDE = {"X-Forwarded-For": "1.2.3.4"}


def finished(client, request_id):
    deadline = time.time() + 10
    while time.time() < deadline:
        state = client.get(f"/api/request/{request_id}/progress").get_json()
        if state["status"] != "pending":
            return state
        time.sleep(0.02)
    raise AssertionError("still pending")


def test_a_reply_can_be_stopped(tmp_path):
    writing, let_go = threading.Event(), threading.Event()

    class Endless(EchoLegionOrchestrator):
        def process_input(self, user_input, modality, context=None):
            context["stream_callback"]("Off track")
            writing.set()
            assert let_go.wait(10)  # a model that is still reading can't be interrupted
            for _ in range(1000):
                raise_if_cancelled()
                time.sleep(0.01)
            raise AssertionError("never stopped")

    dashboard = build_dashboard(tmp_path)
    dashboard.orchestrator = Endless(dashboard.memory_service)
    client = dashboard.app.test_client()
    assert client.post("/api/request/r1/stop", headers=OUTSIDE).status_code == 401
    pair_client(client, dashboard)
    asked = {"message": "hi", "session_id": "s1", "transport": "legion", "request_id": "r1", "resend": True}
    assert client.post("/api/chat", json=asked).get_json()["request_id"] == "r1"
    assert writing.wait(10)
    assert client.post("/api/chat", json=asked).get_json()["request_id"] == "r1"  # the same question, not a second one
    assert len(dashboard.request_threads) == 1
    assert client.post("/api/request/r1/stop").status_code == 200
    state = client.get("/api/request/r1/progress").get_json()
    assert (state["status"], state["partial_response"]) == ("stopped", "")
    worker = dashboard.request_threads["r1"]
    let_go.set()
    worker.join(10)
    assert client.get("/api/request/r1/progress").get_json()["status"] == "stopped"
    assert client.post("/api/request/r1/stop").status_code == 409
    assert not dashboard.request_cancellations


def test_a_stopped_reply_is_not_saved_or_replaced(tmp_path):
    from blackfong_ecosystem.daise import DAISE

    token = CancellationToken()

    class Interrupted:
        provider_name, model = "ollama", "test"

        def generate(self, messages, **options):
            token.cancel()
            raise_if_cancelled()

    memory = build_memory(tmp_path)
    daise = DAISE.__new__(DAISE)
    daise.conversation_memory, daise.memory_chamber, daise.awareness_service = memory, None, None
    daise.event_store = memory.event_store
    with cancellation_scope(token), pytest.raises(RequestCancelled):
        process_request_v1(daise, user_input="hello", agents={"jarvis": JARVISAgent(chat_backend=Interrupted())},
                           routing_keywords={}, context={"session_id": "s1"})
    assert [m["role"] for m in memory.get_session_messages("s1")] == ["user"]


def test_a_photo_can_be_uploaded_as_a_file(hub, tmp_path):
    dashboard, client = hub
    send = lambda raw: client.post("/api/chat", content_type="multipart/form-data", data={
        "message": "What is this?", "session_id": "s1", "transport": "legion", "request_id": "p1",
        "image": (io.BytesIO(raw), "photo.jpg")})
    assert send(b"not a picture").status_code == 400
    assert send(b"x" * 9_000_000).status_code == 413
    assert send(base64.b64decode(picture())).status_code == 202
    finished(client, "p1")
    (path,) = dashboard.orchestrator.context["picture_paths"]
    assert str(tmp_path) in path


def test_large_answers_are_compressed_only_when_asked(hub):
    _, client = hub
    client.post("/api/chat", json={"message": "long " * 500, "session_id": "s1", "background": False})
    plain = client.get("/api/session/s1/messages")
    small = client.get("/api/session/s1/messages", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in plain.headers and small.headers["Content-Encoding"] == "gzip"
    assert json.loads(gzip.decompress(small.data))["messages"] == plain.get_json()["messages"]
    assert len(small.data) < len(plain.data) / 2


@pytest.fixture
def files(tmp_path, hub):
    dashboard, client = hub
    root = tmp_path / "project"
    root.mkdir()
    dashboard.file_workflow = FileWorkflowService(memory_service=dashboard.memory_service, allowed_roots=[root])
    dashboard.file_scope_service = FileScopeService(memory_service=dashboard.memory_service, governed_roots=[root])
    return dashboard, client, root


def test_unchanged_files_and_folders_are_not_sent_again(files):
    _, client, root = files
    target = root / "a.txt"
    target.write_text("one")
    for route, path in (("read", target), ("map", root)):
        ask = lambda **more: client.post(f"/api/files/{route}", json={"path": str(path), **more}).get_json()
        first = ask()
        assert ask(known_version=first["version"]) == {"success": True, "unchanged": True, "version": first["version"]}
        (root / f"new-{route}.txt").write_text("x")
        target.write_text("two " + route)
        assert ask(known_version=first["version"])["version"] != first["version"]


def test_a_file_change_is_shown_then_applied_or_rejected(files):
    dashboard, client, root = files
    target = root / "a.txt"
    target.write_text("one\n")
    cards = lambda: client.get("/api/legion/capabilities").get_json()["cards"]
    propose = lambda text: dashboard.file_workflow.propose(path=str(target), proposed_content=text)["proposal"]["proposal_id"]
    decide = lambda card, decision: client.post(f"/api/legion/cards/{card}", json={"decision": decision})

    first = propose("two\n")
    (card,) = cards()
    assert card["id"] == first and card["can_apply"] and "-one" in card["diff"] and "+two" in card["diff"]
    stranger = dashboard.app.test_client()
    assert stranger.post(f"/api/legion/cards/{first}", json={"decision": "apply"}, headers=OUTSIDE).status_code == 401
    assert decide(first, "maybe").status_code == 400
    assert decide(first, "apply").status_code == 200
    assert target.read_text() == "two\n" and cards() == []
    assert decide(first, "apply").status_code == 409

    assert decide(propose("three\n"), "reject").status_code == 200
    stale = propose("four\n")
    target.write_text("edited meanwhile\n")
    assert decide(stale, "apply").status_code == 409
    assert target.read_text() == "edited meanwhile\n"

    long = propose("\n".join(map(str, range(MAX_DIFF_LINES + 5))))
    (card,) = cards()
    assert not card["can_apply"] and not card["diff"] and card["note"]
    assert decide(long, "apply").status_code == 409
    assert target.read_text() == "edited meanwhile\n"


PRIVATE = (".env", ".env.local", "legion_pairing_token.txt", "device_registry.json", "release.keystore", "api_tokens.json.bak")


@pytest.mark.parametrize("name", PRIVATE)
def test_private_files_cannot_be_opened_or_changed_remotely(files, name):
    dashboard, client, root = files
    (root / name).write_text("SECRET=hunter2")
    reply = client.post("/api/files/read", json={"path": str(root / name)})
    assert reply.status_code == 403 and b"hunter2" not in reply.data
    assert not dashboard.file_workflow.propose(path=str(root / name), proposed_content="x")["success"]
    assert not dashboard.file_workflow.read(str(root / name)).get("success")
    assert b"hunter2" not in client.get("/api/legion/capabilities").data


@pytest.mark.parametrize("spelling", ["id_rsa::$DATA", ".env::$DATA", ".env.", "id_rsa. ", "token.txt..", "release.key:stream"])
def test_other_windows_spellings_of_a_private_name_count_too(spelling):
    assert is_private_file(f"folder/{spelling}")


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows opens these spellings")
@pytest.mark.parametrize("ending", ["::$DATA", ".", " "])
def test_windows_cannot_be_talked_into_opening_a_private_file(files, ending):
    _, client, root = files
    (root / "id_rsa").write_text("SECRET=hunter2")
    reply = client.post("/api/files/read", json={"path": str(root / "id_rsa") + ending})
    assert b"hunter2" not in reply.data


@pytest.mark.parametrize("name", [".env.example", "tokenizer.py", "secrets_guide.md", "keyboard.json", "main.py"])
def test_ordinary_files_stay_readable(files, name):
    _, client, root = files
    (root / name).write_text("hello")
    assert client.post("/api/files/read", json={"path": str(root / name)}).status_code == 200


def test_quick_actions_can_be_edited_and_bad_ones_are_left_out(tmp_path):
    path = tmp_path / "quick_actions.json"
    assert [a["title"] for a in quick_actions(path)] == [a["title"] for a in DEFAULT_QUICK_ACTIONS]
    path.write_text(json.dumps([{"title": "Hi", "prompt": "Say hi", "confirm": True}, {"title": "no prompt"}, 5,
                                {"title": "x" * 41, "prompt": "p"}]), encoding="utf-8-sig")
    assert quick_actions(path) == [{"title": "Hi", "prompt": "Say hi", "confirm": True}]
    path.write_text("{broken")
    assert quick_actions(path) == []


def test_only_paired_phones_see_what_this_hub_can_do(hub):
    dashboard, client = hub
    assert "stop" in client.get("/api/legion/capabilities").get_json()["features"]
    assert dashboard.app.test_client().get("/api/legion/capabilities", headers=OUTSIDE).status_code == 401
