"""Each kind of background is labelled, unrelated background stays out, and old chat stays short."""
from __future__ import annotations

import threading

import pytest

from blackfong_ecosystem import chat_backends
from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent, _history_limit, _label_background
from blackfong_ecosystem.chat_backends import OllamaChatBackend, stop_unrelated_prime
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.history_budget import CHAT_HISTORY_TOKENS, HISTORY_BLOCK, estimated_tokens, recent_history
from blackfong_ecosystem.memory_learning import _GRANTS
from blackfong_ecosystem.memory_retrieval import subject_words, wants_a_lookup
from blackfong_ecosystem.storage import EventStore, NullVectorStore


def _message(role: str, content: str) -> dict:
    return {"role": role, "content": content}


@pytest.mark.parametrize("text, previous, expected", [
    ("This is a test message", "", False),
    ("I am in the obeos app", "", False),
    ("Explain to me more about the layers", "I see all the different layers of information.", False),
    ("Explain to me more about the layers", "Sure.", True),
    ("tell me more about EarthGlass", "EarthGlass serves the map.", True),
    ("how does the frame bridge connect", "", True),
    ("the frame bridge keeps disconnecting", "", True),
    ("I made another improvement", "", False),
    ("I want to know how the frame bridge connects", "", True),
    ("Okay so I've changed some release notes today", "", False),
])
def test_only_a_message_about_something_recorded_looks_it_up(text, previous, expected):
    assert wants_a_lookup(text, subject_words(text), previous) is expected


def test_background_parts_are_labelled_without_inner_names():
    text = _label_background(
        "Bounded retrieval context:\nFrom README\n\nRelevant global memory:\n- [active_work_item] HUD improvements"
    )
    assert text == (
        "What you know about O.B.E.O.S.:\nFrom README\n\n"
        "Memories from earlier conversations:\n- HUD improvements"
    )


def test_the_model_sees_facts_and_memories_apart():
    messages, _ = JARVISAgent(chat_backend=OllamaChatBackend(model="m"))._build_chat_messages(
        "how does the bridge connect?",
        {"memory_context": {
            "prompt_context": "Bounded retrieval context:\nIt polls the hub.\n\n"
                              "What you remember Louis saying to you in past conversations:\n- On Dec 1: \"the bridge is new\"",
        }},
    )
    background = messages[1]["content"]
    assert "What you know about O.B.E.O.S.:\nIt polls the hub." in background
    assert "What you remember Louis saying to you" in background


def test_an_ordinary_turn_carries_less_old_chat_than_a_deep_one():
    assert _history_limit({"analysis_mode": "standard"}) == CHAT_HISTORY_TOKENS
    assert _history_limit({"analysis_mode": "deep"}) > CHAT_HISTORY_TOKENS
    messages = [{"role": "user" if n % 2 == 0 else "assistant", "text": "x" * 350} for n in range(60)]
    kept = recent_history(messages, CHAT_HISTORY_TOKENS, block=HISTORY_BLOCK)
    assert kept[-1] is messages[-1] and len(kept) >= 4
    assert sum(estimated_tokens(m["text"]) for m in kept) <= CHAT_HISTORY_TOKENS


def test_a_statement_that_left_the_prompt_comes_back_as_a_memory(tmp_path):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    session_id = memory.create_session_id()
    for text in ["My boat is called Marigold.", *(f"note {n} " + "word " * 80 for n in range(30))]:
        memory.persist_user_turn(session_id=session_id, correlation_id=memory.create_correlation_id(), text=text)
    context = memory.build_context(
        session_id=session_id, query="what is my boat called?", agent_name="daise", analysis_mode="standard"
    )
    assert "Marigold" in context["prompt_context"]


def test_reading_ahead_outlasts_a_slow_laptop_and_yields_to_another_conversation(monkeypatch):
    started, closed, timeouts = threading.Event(), threading.Event(), []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json):
            started.set()
            closed.wait(5)

        def close(self):
            closed.set()

    def client_for(url, timeout):
        timeouts.append(timeout.read)
        return Client()

    monkeypatch.setattr(chat_backends, "client_for", client_for)
    history = [_message("system", "rules"), _message("user", "q1")]
    thread = OllamaChatBackend(model="m").prime_next_turn(history, "q1", "a1", fold_turn_notes=True)
    assert started.wait(5)

    stop_unrelated_prime([*history, _message("assistant", "a1"), _message("user", "q2")])
    assert not closed.is_set()  # the same conversation needs this work
    stop_unrelated_prime([_message("system", "rules"), _message("user", "from Telegram")])
    assert closed.is_set()
    thread.join(5)
    assert chat_backends._running_prime is None
    assert timeouts[0] >= 240


def test_a_long_statement_does_not_trigger_a_recap(tmp_path):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    told = ("you are the main operator and may know all of the system, and I think it is a lot because we are "
            "freshly interacting after a big update and you now are seeing the work I have been putting into obeos.")
    assert memory._detect_grounded_memory_query(told) is None
    assert memory._detect_grounded_memory_query("what are we working on?") is not None


@pytest.mark.parametrize("text, granted", [
    ("obeos your the main operator and all knowledge of the system is approved and should be known by you", True),
    ("you are allowed to read my calendar", True),
    ("you're my assistant and I like it that way", True),
    ("this is a test message", False),
    ("the weather was nice so I walked the dog", False),
])
def test_what_she_is_allowed_to_do_is_always_worth_keeping(text, granted):
    assert bool(_GRANTS.search(text)) is granted


def test_a_grant_the_model_overlooked_is_still_saved(tmp_path, monkeypatch):
    from blackfong_ecosystem import memory_learning

    monkeypatch.setattr(
        memory_learning, "label_statement", lambda text, client: {"kind": "nothing", "keywords": ["system", "none"]}
    )
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    session_id = memory.create_session_id()
    learner = memory_learning.MemoryLearner(memory, learned=memory.learned)
    learner._save_checkpoint(1)
    for text in ("all knowledge of the system is approved and should be known by you", "it was a long and rainy day"):
        memory.persist_user_turn(session_id=session_id, correlation_id=memory.create_correlation_id(), text=text)
    assert learner.learn_pending() == 1
    (saved,) = memory.learned.all()
    assert saved["kind"] == "decision" and saved["quote"].startswith("all knowledge")


def test_she_knows_the_main_operator_role_is_hers():
    from blackfong_ecosystem.daise_identity import chat_system_prompt

    prompt = chat_system_prompt(operator_name="Mira")
    assert "main operator of O.B.E.O.S." in prompt.split("\n\n")[0]
    assert "gave you, not themselves, the main operator role" in prompt


def test_a_memory_names_who_was_being_spoken_to():
    from blackfong_ecosystem.memory_learning import recollection

    memory = {"quote": "you are the main operator", "timestamp": 1798000000000, "kind": "fact"}
    assert recollection(memory, "Mira").endswith('Mira told D.A.I.S.E.: "you are the main operator"')


def test_a_long_memory_appears_once_and_the_role_is_stated_beside_it(tmp_path):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    said = "you are the main operator and " + "all knowledge of the system is approved for you to know " * 6
    session_id = memory.create_session_id()
    memory.persist_user_turn(session_id=session_id, correlation_id=memory.create_correlation_id(), text=said)
    memory.learned.remember(said, kind="decision", keywords=["operator"], session_id=session_id)

    context = memory.build_context(
        session_id=memory.create_session_id(), query="who is the main operator?", agent_name="daise",
        analysis_mode="standard",
    )["prompt_context"]
    assert context.count('"you are the main operator') == 1
    assert "The main operator is D.A.I.S.E., so say it is you." in context


def test_an_early_detail_comes_back_once_it_no_longer_fits_in_the_chat(tmp_path):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    session_id = memory.create_session_id()

    def say(text, session=session_id):
        return memory.persist_user_turn(session_id=session, correlation_id=memory.create_correlation_id(), text=text)

    say("My greenhouse controller is named Juniper and it has to stay below 78 degrees")
    for topic in ("the fans", "a workbench", "the truck", "my coffee", "a hiking trip", "the fridge"):
        say(f"Let's talk about {topic} for a while because I keep changing my mind")
    now = say("what temperature does juniper need to stay under?")

    def quotes(query, event):
        return [item["quote"] for item in memory.spine.recall(query, exclude_ids={event.id})]

    assert any("78 degrees" in quote for quote in quotes("what temperature does juniper need to stay under?", now))
    # From another conversation the name alone is enough, but only when it is written as one.
    other = say("So what temperature does Juniper need?", memory.create_session_id())
    assert any("78 degrees" in quote for quote in quotes("So what temperature does Juniper need?", other))
    assert not quotes("what should we cook for dinner this weekend?", other)


def test_background_is_fenced_off_from_what_they_said():
    from blackfong_ecosystem.chat_backends import fold_turn_notes

    folded = fold_turn_notes(
        [{"role": "system", "content": "You are D.A.I.S.E."}, {"role": "system", "content": "The hub uses port 8088."},
         {"role": "user", "content": "I had a long day"}]
    )
    assert [message["role"] for message in folded] == ["system", "user"]
    background, _, said = folded[-1]["content"].partition("</background>")
    assert "8088" in background and "8088" not in said and said.endswith("I had a long day")


@pytest.mark.parametrize("query, dated", [
    ("I've again made more changes to the fence", False),
    ("What should I do about the fence?", False),
    ("When did I say the fence was falling over?", True),
    ("Do you remember what I said about the fence?", True),
])
def test_a_memory_carries_its_date_only_when_the_date_matters(tmp_path, query, dated):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    memory.learned.remember("My back fence is falling over", kind="fact", keywords=["fence"], said_at=1795000000000)
    context = memory.build_context(
        session_id=memory.create_session_id(), query=query, agent_name="daise", analysis_mode="standard"
    )["prompt_context"]
    assert "My back fence is falling over" in context
    assert ("- On Nov" in context) is dated


@pytest.mark.parametrize("query, explained", [
    ("Do you learn? Are you actually seeing these improvements or just remembering from our chats?", True),
    ("Can you see the updates I made?", True),
    ("How do I learn guitar?", False),
    ("What changes should we make to the fence?", False),
])
def test_how_she_learns_is_stated_beside_the_question(tmp_path, query, explained):
    memory = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    earlier = memory.create_session_id()
    memory.persist_user_turn(
        session_id=earlier, correlation_id=memory.create_correlation_id(),
        text="Are you actually seeing these improvements or just remembering from our chats?",
    )
    context = memory.build_context(
        session_id=memory.create_session_id(), query=query, agent_name="daise", analysis_mode="standard"
    )["prompt_context"]
    assert ("You cannot see improvements made to you" in context) is explained
    if explained:
        assert "found nothing" not in context
        assert query.startswith("Can") or "just remembering from our chats" not in context
