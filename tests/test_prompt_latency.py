"""Prompt shape rules that keep a local model's cached conversation usable between turns."""
from __future__ import annotations

import contextlib
import dataclasses
from pathlib import Path

import pytest

from blackfong_ecosystem import backend_warmup, chat_backends, memory_learning, model_routing
from blackfong_ecosystem.chat_backends import OllamaChatBackend, fold_turn_notes
from blackfong_ecosystem.config import ChatSettings
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise_identity import chat_system_prompt
from blackfong_ecosystem.memory_retrieval import is_on_subject, subject_words
from blackfong_ecosystem.project_docs import word_pattern
from blackfong_ecosystem.storage import EventStore, NullVectorStore


def _message(role: str, content: str) -> dict:
    return {"role": role, "content": content}


HISTORY = [_message("system", "rules"), _message("user", "q1"), _message("assistant", "a1")]


@pytest.fixture
def memory(tmp_path: Path) -> ConversationMemoryService:
    return ConversationMemoryService(
        event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore()
    )


@pytest.fixture
def posted(monkeypatch):
    payloads: list[dict] = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"model": payloads[-1]["model"]}

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def post(self, url, json):
            payloads.append(json)
            return Response()

    monkeypatch.setattr(chat_backends, "client_for", lambda *a, **k: Client())
    monkeypatch.setattr(backend_warmup, "client_for", lambda *a, **k: Client())
    return payloads


def test_changing_notes_leave_everything_before_the_new_message_identical():
    dry = fold_turn_notes([*HISTORY, _message("system", "dry"), _message("user", "q2")])
    wet = fold_turn_notes([*HISTORY, _message("system", "wet"), _message("user", "q2")])

    assert dry[:-1] == wet[:-1] == HISTORY
    assert "dry" in dry[-1]["content"] and dry[-1]["content"].endswith("q2")
    assert "not written by the user" in dry[-1]["content"]


def test_fold_does_not_alter_its_input_or_a_prompt_without_notes():
    messages = [*HISTORY, _message("user", "q2")]
    assert fold_turn_notes(messages) == messages

    with_notes = [*HISTORY, _message("system", "note"), _message("user", "q2")]
    fold_turn_notes(with_notes)
    assert with_notes[-1]["content"] == "q2"


def test_history_window_start_moves_once_per_block_not_every_turn(memory):
    session_id = memory.create_session_id()
    starts = []
    for index in range(12):
        correlation_id = memory.create_correlation_id()
        memory.persist_user_turn(session_id=session_id, correlation_id=correlation_id, text=f"q{index}")
        memory.persist_agent_response(
            session_id=session_id, correlation_id=correlation_id, agent_name="daise",
            response_text=f"a{index}", confidence=0.9,
        )
        limit = memory._stable_transcript_limit(session_id, 6)
        window = memory.get_session_messages(session_id, limit=limit)
        assert len(window) <= 11
        assert window[-1]["text"] == f"a{index}"
        starts.append(window[0]["event_id"])

    assert len(set(starts)) == 4


def test_latest_requested_name_replaces_the_earlier_one(memory):
    session_id = memory.create_session_id()
    for text in ('Call me "Five". We are working on the HUD.', "you can call me by my name Louis."):
        memory.persist_user_turn(
            session_id=session_id, correlation_id=memory.create_correlation_id(), text=text
        )

    for query_memories in (None, list(reversed(memory.list_global_memories(query="", limit=8)))):
        profile = memory.operator_profile_snapshot(session_id=session_id, global_memories=query_memories)
        assert profile["preferred_name"] == "Louis"
        assert not any("Five" in fact for fact in profile["fact_statements"])


def test_priming_sends_the_finished_exchange_without_private_notes(posted):
    messages = [*HISTORY, _message("system", "secret note"), _message("user", "q2")]
    thread = OllamaChatBackend(model="m").prime_next_turn(
        messages, "q2", "a2", fold_turn_notes=True, num_ctx=8192, num_gpu=0, num_thread=8
    )
    thread.join(timeout=5)

    (payload,) = posted
    assert payload["messages"][:5] == [*HISTORY, _message("user", "q2"), _message("assistant", "a2")]
    assert "secret note" not in str(payload)
    # A different num_ctx, num_gpu or num_thread would make Ollama reload the model.
    assert payload["options"] == {"num_ctx": 8192, "num_predict": 1, "num_gpu": 0, "num_thread": 8}


def test_every_request_loads_her_model_the_same_way(posted, monkeypatch):
    """One caller with different load options costs a reload of several seconds, there and back."""
    settings = dataclasses.replace(ChatSettings.from_env(), daise_backend="ollama", daise_num_thread=6)
    for module in (backend_warmup, memory_learning, model_routing):
        monkeypatch.setattr(module, "chat_settings", settings)
    turn = model_routing.backend_options_for_context({}, "daise")
    backend = OllamaChatBackend(model="m")
    backend.prime_next_turn([*HISTORY, _message("user", "q2")], "q2", "a2", **turn).join(timeout=5)
    backend_warmup.warm_selected_model()
    with contextlib.suppress(KeyError):  # the stand-in reply carries no message
        memory_learning.label_statement("I live in Ohio.", chat_backends.client_for())
    with contextlib.suppress(Exception):
        backend.generate([*HISTORY, _message("user", "q2")], **turn)

    loads = [{k: p["options"].get(k) for k in ("num_ctx", "num_gpu", "num_thread")} for p in posted]
    assert len(loads) == 4
    assert loads == [{"num_ctx": turn["num_ctx"], "num_gpu": turn["num_gpu"], "num_thread": 6}] * 4
    # Each request restarts the unloading timer, so one short time would unload her model for everybody.
    assert {p["keep_alive"] for p in posted} == {settings.daise_keep_alive}


def test_her_model_is_loaded_again_only_when_it_is_gone(monkeypatch):
    answers = iter([True, None, False, True])  # loaded, Ollama not answering, unloaded, loaded
    warmed = []

    class Stop:
        waits = 0

        def wait(self, _seconds):
            self.waits += 1
            return self.waits > 4

    monkeypatch.setattr(backend_warmup, "selected_model_is_loaded", lambda: next(answers))
    monkeypatch.setattr(backend_warmup, "warm_selected_model", lambda: warmed.append(True))
    settings = dataclasses.replace(ChatSettings.from_env(), daise_backend="ollama", daise_keep_alive="-1m")
    monkeypatch.setattr(backend_warmup, "chat_settings", settings)
    backend_warmup.keep_selected_model_loaded(Stop())
    assert warmed == [True]

    monkeypatch.setattr(backend_warmup, "chat_settings", dataclasses.replace(settings, daise_keep_alive="30m"))
    backend_warmup.keep_selected_model_loaded(Stop())  # a chosen time is respected
    assert warmed == [True]


def test_sorting_memories_reads_the_question_once(memory, monkeypatch):
    seen = []
    monkeypatch.setattr(memory, "_detect_grounded_memory_query", lambda query: seen.append(query))
    candidates = [{"id": str(n), "text": f"fact {n}", "metadata": {}} for n in range(50)]
    ranked = memory._rank_memory_candidates(candidates, query="what now?", agent_name=None, session_id=None)
    assert len(ranked) == 50 and seen == ["what now?"]


def test_warmup_reads_the_same_instructions_a_real_turn_sends(posted):
    assert backend_warmup.warm_selected_model()["status"] == "ready"
    assert posted[0]["messages"][0] == _message("system", chat_system_prompt())


def test_default_ollama_address_skips_the_windows_ipv6_lookup():
    assert ChatSettings().ollama_url == "http://127.0.0.1:11434"


class NearestNeighbours:
    """Like a real index: always returns something, however unrelated."""

    def __init__(self, text: str, path: str = "notes.md", relevance: float = 0.45):
        self.searches = 0
        self.hit = {
            "id": "n1", "text": text, "relevance": relevance, "distance": 1.0, "metadata": {"path": path},
        }

    def search(self, query, k=4, **kwargs):
        self.searches += 1
        return [dict(self.hit)]

    def upsert(self, **kwargs):
        return None


@pytest.mark.parametrize("text", ["hi", "hello there", "what time is it", "why that one", "thanks"])
def test_small_talk_does_not_search_the_knowledge_index(memory, text):
    memory.vector_store = NearestNeighbours("Brutal murders in New York.")
    result = memory._retrieve_semantic_context(
        query=text, retrieval_profile="standard", skip_vector_search=False
    )
    assert result["context"] == ""
    assert memory.vector_store.searches == 0


def test_unrelated_and_library_neighbours_are_dropped_but_relevant_ones_stay(memory):
    def context(query, **neighbour):
        memory.vector_store = NearestNeighbours(**neighbour)
        return memory._retrieve_semantic_context(
            query=query, retrieval_profile="standard", skip_vector_search=False
        )["context"]

    question = "how does the frame bridge connect"
    assert context(question, text="Brutal murders in New York.", relevance=0.6) == ""
    assert "polls the hub" in context(question, text="The frame bridge polls the hub.")
    library = "C:/x/venv/Lib/site-packages/frame/bridge.py"
    assert context(question, text="The frame bridge class.", path=library, relevance=0.9) == ""


def test_one_shared_word_needs_a_close_match():
    subjects = subject_words("my day was rough")
    assert subjects == {"rough"}
    assert not is_on_subject({"text": "a rough night in the alley", "relevance": 0.45}, subjects, [])
    assert is_on_subject({"text": "a rough night in the alley", "relevance": 0.55}, subjects, [])


def test_a_comic_page_is_not_about_the_sky():
    subjects = subject_words("why is the sky blue?")
    page = {"text": "AS THE BLUE SKY BRINGS LIGHT TO EVERY DAY", "relevance": 0.42, "collection": "comics"}
    assert not is_on_subject(page, subjects, [])
    assert is_on_subject(page, subjects, ["comics"])  # the question named the series
    assert is_on_subject({**page, "relevance": 0.6}, subjects, [])
    assert is_on_subject({**page, "collection": ""}, subjects, [])


@pytest.mark.parametrize("word, text, found", [
    ("car", "events that carry a display budget", False),
    ("planes", "planetary layers", False),
    ("planes", "a plane landed", True),
    ("scan", "it scanned the ports", True),
    ("earth", "EarthGlass serves the map", True),
    ("3000", "port 30001", False),
])
def test_a_word_matches_its_endings_but_not_a_longer_word(word, text, found):
    assert bool(word_pattern(word).search(text)) is found


def test_warmup_includes_the_operator_name_a_real_turn_sends(posted, monkeypatch):
    from blackfong_ecosystem.conversation_memory import conversation_memory_service
    from blackfong_ecosystem.daise_identity import chat_system_prompt

    monkeypatch.setattr(conversation_memory_service, "warm_for_chat", lambda: "Mira")
    backend_warmup.warm_selected_model()
    assert posted[0]["messages"][0]["content"] == chat_system_prompt(operator_name="Mira")


def test_warmup_continues_when_memory_is_unavailable(posted, monkeypatch):
    from blackfong_ecosystem.conversation_memory import conversation_memory_service

    def broken():
        raise RuntimeError("locked")

    monkeypatch.setattr(conversation_memory_service, "warm_for_chat", broken)
    assert backend_warmup.warm_selected_model()["status"] == "ready"


def test_next_step_guidance_names_recorded_work_and_skips_stored_questions(memory):
    from blackfong_ecosystem.daise import DAISE

    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )
    topics = ["what can i do to improve obeos?", "Time is it", "OBEOS file visibility"]
    guidance = daise._build_grounded_improvement_guidance(work_topics=topics)
    assert "OBEOS file visibility" in guidance
    assert "what can i do" not in guidance and "Time is it" not in guidance

    assert "think it through yourself" in daise._build_grounded_improvement_guidance(work_topics=topics[:2])
