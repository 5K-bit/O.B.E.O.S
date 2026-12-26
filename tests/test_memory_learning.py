"""D.A.I.S.E. keeps what the operator tells her, in their words, and drops it when asked."""

import time

import pytest

from blackfong_ecosystem import memory_learning
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise import DAISE
from blackfong_ecosystem.events import Event
from blackfong_ecosystem.memory_learning import CHECKPOINT, statements
from blackfong_ecosystem.storage import EventStore, NullVectorStore

LASTING = {
    "my dog Rex sees the vet in March": {"kind": "fact", "keywords": ["pet", "appointment"]},
    "I prefer short answers on the glasses": {"kind": "preference", "keywords": ["length", "none"]},
}


@pytest.fixture
def memory(tmp_path):
    return ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())


@pytest.fixture
def asked(monkeypatch):
    """Statements shown to a stand-in model that knows which ones last."""
    seen = []

    def label(text, client):
        seen.append(text)
        return LASTING.get(text, {"kind": "nothing", "keywords": ["none", "none"]})

    monkeypatch.setattr(memory_learning, "label_statement", label)
    return seen


def _say(memory, *texts, session="s"):
    if memory.learner._checkpoint() is None:
        memory.learner._save_checkpoint(int(time.time() * 1000) - 1)
    for text in texts:
        memory.persist_user_turn(session_id=session, correlation_id="c", text=text)
        time.sleep(0.003)


def _prompt(memory, query, session="new"):
    return memory.build_context(session_id=session, query=query, analysis_mode="standard")["prompt_context"]


def test_a_statement_is_kept_word_for_word_and_recalled_in_a_new_conversation(memory, asked):
    _say(memory, "hi", "my dog Rex sees the vet in March", "that was really very fast")
    assert memory.learner.learn_pending() == 1
    assert '"my dog Rex sees the vet in March"' in _prompt(memory, "when is my dog's appointment")
    assert '"my dog Rex sees the vet in March"' in _prompt(memory, "do I have a pet")  # by its keyword
    assert "Rex" not in _prompt(memory, "suggest a pasta recipe")


def test_only_new_statements_are_labelled(memory, asked):
    _say(memory, "my dog Rex sees the vet in March")
    memory.learner.learn_pending()
    asked.clear()
    assert memory.learner.learn_pending() == 0 and asked == []


def test_questions_secrets_and_commands_never_reach_the_model(memory):
    text = (
        "The boat is painted green. What colour should the sail be?\nmy wifi password is hunter2 today\n"
        "please remember that I like tea\nthe card is 4111 1111 1111 1111 right"
    )
    assert statements(text, memory._looks_like_question_topic) == ["The boat is painted green."]


def test_a_correction_replaces_what_was_said_before(memory):
    memory.learned.remember("the lantern port is 8080", said_at=1_000)
    memory.learned.remember("the lantern port is 9090", said_at=2_000)
    assert [m["quote"] for m in memory.learned.recall("which port does the lantern use")] == ["the lantern port is 9090"]


def test_tool_conversations_are_not_learned(memory, asked, monkeypatch):
    monkeypatch.setattr(memory.learner, "enabled", True)
    _say(memory, "my dog Rex sees the vet in March", session="probe-session")
    memory.learner.turn_finished(session_id="probe-session", origin="probe")
    assert memory.learner.learn_pending() == 0 and asked == []


def test_history_from_before_learning_began_is_left_alone(memory, asked, monkeypatch):
    memory.persist_user_turn(session_id="old", correlation_id="c", text="my dog Rex sees the vet in March")
    time.sleep(0.005)
    monkeypatch.setattr(memory.learner, "enabled", True)
    memory.learner.turn_finished(session_id="s", started_ms=int(time.time() * 1000))
    memory.learner.pause()
    assert memory.event_store.count_events(type=CHECKPOINT) == 1
    assert memory.learner.learn_pending() == 0 and asked == []


def test_a_new_turn_stops_learning_and_nothing_is_lost(memory, monkeypatch):
    _say(memory, "my dog Rex sees the vet in March", "I prefer short answers on the glasses")
    first = []

    def interrupted(text, client):
        if first:
            memory.learner.pause()
            assert client.is_closed
            raise RuntimeError("closed")
        first.append(text)
        return LASTING[text]

    monkeypatch.setattr(memory_learning, "label_statement", interrupted)
    with pytest.raises(RuntimeError):
        memory.learner.learn_pending()
    monkeypatch.setattr(memory_learning, "label_statement", lambda text, client: LASTING[text])
    assert memory.learner.learn_pending() == 1
    assert len(memory.learned.all()) == 2


def _daise(memory):
    return DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )


def test_remember_show_and_forget_commands(memory):
    daise = _daise(memory)

    def tell(text):
        return daise._grounded_truth_response(text, session_id="s") or {}

    assert "nothing they have said is saved" in tell("what do you know about me?")["response"]
    assert "you saved" in tell("Remember that my locker number is 212")["response"]
    assert "locker number is 212" in tell("what do you know about me?")["response"]
    assert "you deleted" in tell("forget about my locker")["response"]
    assert memory.learned.all() == []
    assert "nothing about that" in tell("forget about my locker")["response"]
    for ordinary in ("do you remember my locker number", "remember when we met", "forget it", "remember me"):
        assert tell(ordinary).get("kind") != "memory_command"


def test_forgetting_covers_what_was_said_but_not_yet_learned(memory, asked):
    _say(memory, "my dog Rex sees the vet in March")
    memory.learned.forget("my dog")
    assert memory.learner.learn_pending() == 0 and asked == []


def test_learning_events_do_not_crowd_out_other_memory(memory):
    memory.persist_user_turn(session_id="s", correlation_id="c", text='Call me "Mira".')
    for index in range(120):
        memory.event_store.add_event(
            Event.new(source="daise", type=CHECKPOINT, payload={"through_ms": index}, confidence=1.0)
        )
    assert memory._latest_stated_operator_name() == "Mira"


def test_the_message_being_answered_is_not_repeated_as_background():
    from blackfong_ecosystem.agents.jarvis_agent import _without_echoes

    context = "Operator profile:\n- Active work: Dana visits on Friday; sensor modules\n- Current shared focus: Dana visits on Friday."
    kept = _without_echoes(context, "My sister Dana visits on Friday.")
    assert "Dana" not in kept and "- Active work: sensor modules" in kept
