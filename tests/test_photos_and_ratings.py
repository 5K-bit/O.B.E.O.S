from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from blackfong_ecosystem import operational_interfaces
from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent
from blackfong_ecosystem.chat_backends import ChatBackendResult, fold_turn_notes
from blackfong_ecosystem.daise.reasoning_pipeline import process_request_v1
from tests.test_legion_dashboard import EchoLegionOrchestrator, build_dashboard, pair_client


def picture(size=(2000, 1000), kind="JPEG", **options) -> str:
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **options)
    return base64.b64encode(out.getvalue()).decode()


class SpyOrchestrator(EchoLegionOrchestrator):
    def process_input(self, user_input, modality, context=None):
        self.context = dict(context or {})
        return super().process_input(user_input, modality, context)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    class Paths:
        artifacts_root = tmp_path / "artifacts"

        def __getattr__(self, name):
            return getattr(real, name)

    real = operational_interfaces.paths
    dashboard = build_dashboard(tmp_path)
    monkeypatch.setattr(operational_interfaces, "paths", Paths())
    dashboard.orchestrator = SpyOrchestrator(dashboard.memory_service)
    client = dashboard.app.test_client()
    pair_client(client, dashboard)
    return dashboard, client


def say(client, **body):
    return client.post("/api/chat", json={"background": False, "transport": "legion", "session_id": "s1", **body})


def test_a_photo_is_kept_small_without_its_location(hub, tmp_path):
    dashboard, client = hub
    exif = Image.Exif()
    exif[0x0110] = "secret phone"
    exif.get_ifd(0x8825)[1] = "N"
    assert say(client, message="What is this?", image_base64=picture(exif=exif)).status_code == 200
    (path,) = dashboard.orchestrator.context["picture_paths"]
    assert str(tmp_path) in path
    with Image.open(path) as kept:
        assert kept.size == (1024, 512) and not kept.getexif()
    shown = client.get("/api/session/s1/messages").get_json()["messages"][0]["text"]
    assert shown == "What is this?\n\n[photo attached]"


def test_a_photo_needs_no_words_and_plain_messages_carry_none(hub):
    dashboard, client = hub
    assert say(client, message="", image_base64=picture(kind="PNG")).status_code == 200
    assert say(client, message="hello").status_code == 200
    assert dashboard.orchestrator.context["picture_paths"] == []
    assert say(client, message="").status_code == 400


@pytest.mark.parametrize("bad", ["not base64!", base64.b64encode(b"<svg/>").decode(), picture(kind="GIF"), 5, "A" * 12_000_000],
                         ids=["text", "svg", "gif", "number", "huge"])
def test_things_that_are_not_photos_are_refused(hub, tmp_path, bad):
    _, client = hub
    response = say(client, message="look", image_base64=bad)
    assert response.status_code == 400 and "picture" in response.get_json()["error"]
    assert not (tmp_path / "artifacts" / "chat_pictures").exists()


class SeeingBackend:
    provider_name, model = "ollama", "test"

    def generate(self, messages, **options):
        self.messages, self.options = fold_turn_notes(messages), options
        return ChatBackendResult(text="A red square.", provider="ollama", model="test", metadata={"response_complete": True})


@pytest.mark.parametrize("question", ["What is this?", "create file notes.txt from this", "fix the python code in this", "what time is it?"])
def test_the_photo_reaches_the_model_whatever_is_asked(tmp_path, question):
    from blackfong_ecosystem.daise import DAISE
    from tests.test_legion_dashboard import build_memory

    path = tmp_path / "p.jpg"
    path.write_bytes(b"jpeg bytes")
    memory = build_memory(tmp_path)
    daise = DAISE.__new__(DAISE)
    daise.conversation_memory, daise.memory_chamber, daise.awareness_service = memory, None, None
    daise.event_store = memory.event_store
    backend = SeeingBackend()
    reply = process_request_v1(
        daise, user_input=question, agents={"jarvis": JARVISAgent(chat_backend=backend), "coding": object()},
        routing_keywords={"coding": ["python", "code"]},
        context={"session_id": "s1", "picture_paths": [str(path)]},
    )
    assert reply["response"] == "A red square."
    assert backend.messages[-1]["images"] == [base64.b64encode(b"jpeg bytes").decode()]
    assert question in backend.messages[-1]["content"]
    assert backend.options["disable_chain_fallbacks"] is True


def test_ratings_are_saved_changed_and_removed(hub):
    dashboard, client = hub
    say(client, message="hi")
    messages = lambda: client.get("/api/session/s1/messages").get_json()["messages"]
    mine, reply = messages()
    rate = lambda **body: client.post("/api/feedback", json={"event_id": reply["event_id"], **body})
    assert "feedback" not in reply
    assert rate(rating="up", better="ignored").status_code == 200
    assert messages()[1]["feedback"] == {"rating": "up", "better": ""}
    assert rate(rating="down", better=" Just say hi back. ").status_code == 200
    assert messages()[1]["feedback"] == {"rating": "down", "better": "Just say hi back."}
    context = dashboard.memory_service.build_context(session_id="s1", query="say hi back", agent_name="daise", analysis_mode="standard")
    assert "Just say hi back" not in context["prompt_context"]
    assert rate(rating="none").status_code == 200
    assert "feedback" not in messages()[1]
    for bad in ({"rating": "great"}, {"rating": "down", "better": "x" * 4001}, {"rating": "down", "better": 4}, {"rating": ["up"]}):
        assert rate(**bad).status_code == 400
    assert client.post("/api/feedback", json={"event_id": mine["event_id"], "rating": "up"}).status_code == 400
    assert client.post("/api/feedback", json={"event_id": {"a": 1}, "rating": "up"}).status_code == 400
