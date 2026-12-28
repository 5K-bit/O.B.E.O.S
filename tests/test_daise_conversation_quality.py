"""Ordinary conversation must reach the model as a conversation.

Each case is a real failure from the operator's own chats on 2026-12-26 and 2026-12-28.
"""

from datetime import datetime

import pytest

from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent
from blackfong_ecosystem.chat_backends import BaseChatBackend, ChatBackendError, ChatBackendResult, HeuristicChatBackend, fold_turn_notes
from blackfong_ecosystem.config import ChatSettings, chat_settings
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise_identity import chat_system_prompt
from blackfong_ecosystem.events import Event
from blackfong_ecosystem.model_routing import OllamaRoutingChatBackend, backend_options_for_context
from blackfong_ecosystem.storage import EventStore, NullVectorStore


@pytest.fixture
def memory(tmp_path):
    service = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    for minute, (day, session, text) in enumerate(
        [
            ("2026-05-24", "a", "you might be more aware of what i can do with you than i am right now."),
            ("2026-05-25", "b", "good evening, i am still working on updates to your system as to tinyprogrammer also"),
            ("2026-09-12", "c", "my name is Robin Marsh and i created the whole system"),
            ("2026-10-01", "d", "i am asking random questions and i dont think you are up to par"),
            ("2026-12-20", "e", "my dog Biscuit chewed through the router cable"),
            ("2026-12-20", "e", "i am going to rebuild the porch on saturday"),
        ]
    ):
        event = Event.new(source="user", type="agent_query", payload={"text": text}, confidence=1.0, session_id=session)
        event.timestamp = int(datetime.fromisoformat(f"{day}T09:{minute:02d}:00").timestamp() * 1000)
        service.event_store.add_event(event)
    return service


def _exchange(memory, session_id, said, reply):
    correlation_id = memory.create_correlation_id()
    memory.persist_user_turn(session_id=session_id, correlation_id=correlation_id, text=said)
    memory.persist_agent_response(
        session_id=session_id, correlation_id=correlation_id, agent_name="daise", response_text=reply, confidence=0.9,
        provider="ollama", model="m", execution_time_ms=1.0, success=True,
    )


def _prompt(memory, query, session_id="now"):
    memory.persist_user_turn(session_id=session_id, correlation_id=memory.create_correlation_id(), text=query)
    context = memory.build_context(session_id=session_id, query=query, agent_name="daise", analysis_mode="standard")
    agent = object.__new__(JARVISAgent)
    messages, _ = agent._build_chat_messages(query, {"memory_context": context, "analysis_mode": "standard"})
    return fold_turn_notes(messages)


@pytest.mark.parametrize(
    "said",
    ["good evening", "are you still there?", "so what are you aware of?", "thats the question im asking you.",
     "im thinking about grilling tonight, steak or chicken?", "i feel like you never listen to me", "how was your day"],
)
def test_everyday_messages_reach_the_model_exactly_as_typed(memory, said):
    _exchange(memory, "now", "hey", "Hey, good to hear from you.")
    assert _prompt(memory, said)[-1]["content"] == said


@pytest.mark.parametrize(
    "asked", ["what did we talk about last time?", "you cant see any previous messages?", "do you remember our last conversation?"]
)
def test_the_last_conversation_is_what_comes_back(memory, asked):
    notes = _prompt(memory, asked)[-1]["content"]
    assert "Biscuit chewed through the router cable" in notes
    assert "rebuild the porch" in notes


def test_a_question_about_their_own_life_still_finds_the_answer(memory):
    assert "Biscuit" in _prompt(memory, "what is my dog called?")[-1]["content"]


def test_the_start_of_a_normal_conversation_is_not_forgotten(memory):
    _exchange(memory, "now", "my sister Odette is visiting on friday", "Nice, how long is she staying?")
    for index in range(14):
        _exchange(memory, "now", f"here is another ordinary thing number {index}", "Got it, that makes sense to me.")
    contents = [message["content"] for message in _prompt(memory, "who is visiting me?")]
    assert "my sister Odette is visiting on friday" in contents


def test_a_very_long_conversation_drops_old_messages_rarely(memory):
    """Each time the start moves, the model reads the whole conversation again, about a minute on a laptop."""
    starts = []
    for index in range(40):
        _exchange(memory, "now", f"message {index} " + "with some ordinary words in it " * 4, "a reply of normal length " * 9)
        starts.append(_prompt(memory, "ok", session_id="now")[1]["content"])
    assert 1 < len(set(starts)) <= 6


def test_she_knows_she_has_a_memory():
    prompt = chat_system_prompt(operator_name="Robin")
    assert "stateless" in prompt
    assert "past conversations are saved" in prompt
    assert datetime.now().strftime("%B") in prompt


def test_a_slow_first_word_is_waited_for():
    options = backend_options_for_context({"analysis_mode": "standard"}, "daise")
    assert OllamaRoutingChatBackend._capped_timeout(options, chain_length=1) >= 180
    assert options["temperature"] == chat_settings.daise_temperature


def test_her_model_can_be_changed_without_editing_code(monkeypatch):
    monkeypatch.delenv("BLACKFONG_DAISE_MODEL", raising=False)
    monkeypatch.delenv("BLACKFONG_JARVIS_MODEL", raising=False)
    assert ChatSettings.from_env().daise_model == "gemma4-heretic:latest"
    monkeypatch.setenv("BLACKFONG_DAISE_MODEL", "other:1b")
    assert ChatSettings.from_env().daise_model == "other:1b"


class _Backend(BaseChatBackend):
    provider_name = "ollama"
    model = "m"

    def __init__(self, error=""):
        self.error, self.options = error, []

    def generate(self, messages, **options):
        self.options.append(options)
        if self.error:
            raise ChatBackendError(self.error)
        return ChatBackendResult(text="Ribs it is.", provider="ollama", model="m", metadata={})


@pytest.mark.parametrize("state", ["healthy", "degraded", "unavailable"])
def test_past_trouble_never_stops_her_from_asking_the_model(state):
    """One failure used to mean three minutes of canned replies, or a time limit too short to succeed."""
    backend = _Backend()
    agent = JARVISAgent(chat_backend=backend, fallback_backend=HeuristicChatBackend())
    health = {"state": state, "recent_timeout_count": 3, "repeated_recent_failures": True, "last_backend_error": "timed out"}
    text, details = agent._generate_response(
        "ribs then", {"analysis_mode": "standard", "memory_context": {"backend_health": health, "session_messages": []}}
    )
    assert text == "Ribs it is." and not details["backend_error"]
    assert backend.options[0]["timeout"] == agent._backend_options({"analysis_mode": "standard"})["timeout"]


@pytest.mark.parametrize("error", ["Ollama request timed out after 240s", "connection refused"])
@pytest.mark.parametrize("said", ["hey", "are you still there?", "what should we improve", "tell me more"])
def test_when_the_model_fails_she_says_so_instead_of_reciting_a_script(memory, error, said):
    agent = JARVISAgent(chat_backend=_Backend(error), fallback_backend=HeuristicChatBackend())
    text, details = agent._generate_response(
        said,
        {"analysis_mode": "standard", "memory_context": {
            "session_messages": [], "operator_profile": {"active_work": ["HUD cohesion"]},
            "grounded_conversation_answer": {"answer": "We are still in the middle of HUD cohesion."},
        }},
    )
    assert "language model" in text and "HUD cohesion" not in text
    assert details["backend_error"] == error
    kept = agent._sanitize_session_messages(
        [{"role": "user", "text": said}, {"role": "assistant", "text": text}], current_input="so what now"
    )
    assert kept == []


def test_reading_ahead_uses_the_same_thinking_setting_as_the_real_turn(monkeypatch):
    """Gemma's template puts the setting at the top of the prompt, so a mismatch re-reads everything."""
    from blackfong_ecosystem import backend_warmup, chat_backends

    monkeypatch.setattr(chat_backends, "repeat_last_prime", lambda: None)
    options = backend_options_for_context({"analysis_mode": "standard"}, agent_name="jarvis")
    chat_backends.OllamaChatBackend(model="m").prime_next_turn(
        [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], "hi", "hey", **options
    )
    assert options["think"] is False and chat_backends._last_prime[1]["think"] is False

    sent = {}

    class Client:
        close = staticmethod(lambda: None)
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def post(self, url, json): sent.update(json); raise RuntimeError("enough")

    monkeypatch.setattr(backend_warmup, "client_for", lambda *a, **k: Client())
    backend_warmup.warm_ollama_model()
    assert sent["think"] is False
