"""D.A.I.S.E. reads the project's documents live, and thinks for herself when they are silent."""

import os

import pytest

from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise import DAISE
from blackfong_ecosystem.project_docs import ProjectDocs, project_docs
from blackfong_ecosystem.storage import EventStore, NullVectorStore

BOARD = """# Board

## Open threads, in priority order

1. **Ship the lantern** once CI is green,
   then tell the crew.
2. **Paint the [hull](hull.md).** Blue.

## Pass 3: One voice
Every surface shares one conversation.
"""


@pytest.fixture
def docs(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "STATUS-BOARD.md").write_text(BOARD, encoding="utf-8")
    (tmp_path / "docs" / "lantern.md").write_text(
        "# Lantern\n\nMade by Quillon.\n\n## Restarting the lantern\n\nTurn the brass key twice.\n\n"
        "## History\n\nQuillon was tested on a long shift.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(project_docs, "root", tmp_path)
    return ProjectDocs(tmp_path)


@pytest.fixture
def memory(tmp_path):
    return ConversationMemoryService(
        event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore()
    )


def _guidance(memory, **kwargs):
    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )
    return daise._build_grounded_improvement_guidance(work_topics=[], **kwargs)


def test_open_work_keeps_order_joins_wrapped_lines_and_drops_markup(docs):
    assert docs.open_work() == [
        "Ship the lantern once CI is green, then tell the crew.",
        "Paint the hull. Blue.",
    ]


def test_an_edited_board_is_used_without_being_fed_again(docs, memory):
    assert "Ship the lantern" in _guidance(memory)
    board = docs.root / "docs" / "STATUS-BOARD.md"
    board.write_text(BOARD.replace("Ship the lantern", "Mend the anchor"), encoding="utf-8")
    os.utime(board, (1, 1))
    guidance = _guidance(memory)
    assert "Mend the anchor" in guidance and "Ship the lantern" not in guidance


def test_nothing_recorded_asks_her_to_think_instead_of_stopping(memory):
    guidance = _guidance(memory)
    assert "think it through yourself" in guidance and "your own idea" in guidance


def test_find_returns_the_section_that_answers(docs):
    found = docs.find(["restart", "lantern"])
    assert found["title"] == "Restarting the lantern"
    assert found["text"] == "Turn the brass key twice."
    assert docs.find(["pass", "3"])["title"] == "Pass 3: One voice"


def test_find_accepts_a_lone_project_name_but_not_a_lone_ordinary_word(docs):
    assert docs.find(["quillon"])["path"] == "docs/lantern.md"
    assert docs.find(["shift"]) is None
    assert docs.find(["tired", "after", "long", "shift", "sleep", "rest"]) is None


def test_ordinary_chat_gets_the_document_even_without_a_search_index(docs, memory):
    context = memory.build_context(
        session_id="s", query="how do I restart the lantern", analysis_mode="standard"
    )
    assert "brass key" in context["prompt_context"]
    assert context["citations"][0]["source_path"] == "docs/lantern.md"

    small_talk = memory.build_context(session_id="s", query="hi there", analysis_mode="standard")
    assert not small_talk["citations"]


def test_why_after_a_next_step_answer_gets_the_boards_reason(docs, memory):
    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )

    def ask(text):
        memory.persist_user_turn(session_id="s", correlation_id="c", text=text)
        return daise._grounded_truth_response(text, session_id="s")

    assert (ask("why that one") or {}).get("kind") != "next_step_reason"
    ask("what should we work on next in obeos?")
    reason = ask("why that one")
    assert reason["kind"] == "next_step_reason" and "tell the crew" in reason["response"]


def test_naming_a_robot_is_not_a_question_about_her_own_name(memory):
    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )
    assert not daise._matches_identity_truth("what would you name a little robot that waters my plants")
    assert daise._matches_identity_truth("what do you call yourself")


def test_a_question_is_not_remembered_as_the_operators_project(memory):
    question = "is it too late for me to learn piano at 40"
    memory.persist_user_turn(session_id="s", correlation_id="c", text=question)
    context = memory.build_context(session_id="s", query=question, analysis_mode="standard")
    assert question not in context["prompt_context"]


def test_unrelated_stored_work_stays_out_of_an_ordinary_question(memory):
    memory.persist_user_turn(session_id="old", correlation_id="c", text="I am working on sensor modules.")
    unrelated = memory.build_context(session_id="s", query="suggest a pasta recipe", analysis_mode="standard")
    related = memory.build_context(session_id="s", query="where were we with the sensor modules", analysis_mode="standard")
    assert "sensor modules" not in unrelated["prompt_context"]
    assert "sensor modules" in related["prompt_context"]


def test_background_read_uses_the_window_the_next_turn_will_have(memory):
    for index in range(5):
        memory.persist_user_turn(session_id="s", correlation_id="c", text=f"question {index}")
        memory.persist_agent_response(
            session_id="s", correlation_id="c", agent_name="daise", response_text=f"answer {index}",
            confidence=0.9, provider="ollama", model="m", execution_time_ms=1.0, success=True,
        )
        if index:
            assert expected_next == memory._stable_transcript_limit("s", 6, upcoming=1)
        expected_next = memory._stable_transcript_limit("s", 6, upcoming=3)


def test_background_read_drops_the_oldest_messages_ahead_of_time(monkeypatch):
    import httpx

    from blackfong_ecosystem import chat_backends

    sent = []

    def handler(request):
        import json

        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    monkeypatch.setattr(
        chat_backends, "client_for",
        lambda *args, **kwargs: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    history = [{"role": role, "content": f"{role} {turn}"} for turn in range(3) for role in ("user", "assistant")]
    messages = [{"role": "system", "content": "S"}, *history, {"role": "user", "content": "now"}]
    chat_backends.OllamaChatBackend().prime_next_turn(
        messages, "now", "reply", keep_history=4, fold_turn_notes=True
    ).join(timeout=10)
    assert [m["content"] for m in sent[0]["messages"]] == ["S", "user 2", "assistant 2", "now", "reply", "ok"]
