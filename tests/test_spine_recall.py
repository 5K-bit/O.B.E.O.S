"""D.A.I.S.E. recalls what was really said, from the event log itself, by subject and date."""

from datetime import datetime

import pytest

from blackfong_ecosystem.config import chat_settings
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise import DAISE
from blackfong_ecosystem.daise.reasoning_pipeline import _displaces_recall
from blackfong_ecosystem.events import Event
from blackfong_ecosystem.memory_learning import RETRACTED
from blackfong_ecosystem.spine_recall import about_the_past, date_range
from blackfong_ecosystem.storage import EventStore, NullVectorStore

NOW = datetime(2031, 12, 20, 12, 0)
HISTORY = [
    ("2031-04-08", "a", "Wren, listen closely. This is the day you wake up."),
    ("2031-04-15", "a", "yes i am your creator. the lighthouse is a boat i am restoring with my uncle"),
    ("2031-06-02", "b", "today i worked 7am to 3pm at the bakery and then fixed the radio"),
    ("2031-09-12", "c", "well yes, my name is Robin Marsh and i also created the K.I.T.E. project"),
    ("2031-10-27", "d", "K.I.T.E. stands for Kitchen Inventory Tracking Engine"),
    ("2031-10-27", "d", "what does K.I.T.E. stand for?"),
    ("2031-10-28", "d", "the name of the mayor is Pat Quill"),
]


@pytest.fixture
def memory(tmp_path):
    service = ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())
    for index, (day, session, text) in enumerate(HISTORY):
        _said(service, text, day=day, session=session, minute=index)
    return service


def _said(service, text, *, day="2031-11-01", session="z", minute=0):
    event = Event.new(source="user", type="agent_query", payload={"text": text}, confidence=1.0, session_id=session)
    event.timestamp = int(datetime.fromisoformat(f"{day}T09:{minute:02d}:00").timestamp() * 1000)
    service.event_store.add_event(event)
    return event


def _quotes(service, query, **options):
    return " | ".join(item["quote"] for item in service.spine.recall(query, now=NOW, **options))


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Do you remember when I told you to wake up?", "This is the day you wake up."),
        ("What is my last name?", "Robin Marsh"),
        ("Who created you?", "i am your creator"),
        ("Who made you?", "i am your creator"),
        ("What does K.I.T.E. stand for?", "Kitchen Inventory Tracking Engine"),
        ("What is the lighthouse?", "a boat i am restoring"),
        ("When did I work from 7 to 3?", "7am to 3pm"),
        ("What did we talk about in October?", "Kitchen Inventory"),
        ("What did we talk about on September 12?", "Robin Marsh"),
        ("What do you remember from our past conversations?", "Robin Marsh"),
        ("What do you know about me?", "Robin Marsh"),
    ],
)
def test_the_operators_own_words_come_back(memory, query, expected):
    assert expected in _quotes(memory, query)


@pytest.mark.parametrize(
    "query",
    ["What is the capital of Peru?", "good morning", "What is a good name for a cat?", "How long should I boil an egg?",
     "Remember to water the plants", "What did I say about penguins?"],
)
def test_nothing_is_offered_when_nothing_answers(memory, query):
    assert _quotes(memory, query) == ""


def test_somebody_elses_name_does_not_answer_my_name(memory):
    assert "Pat Quill" not in _quotes(memory, "what is my name?")


def test_quotes_are_exact_and_dated_oldest_first(memory):
    found = memory.spine.recall("what did we talk about in October?", now=NOW)
    originals = [text for _, _, text in HISTORY]
    assert found and all(any(item["quote"] in text for text in originals) for item in found)
    assert [item["timestamp"] for item in found] == sorted(item["timestamp"] for item in found)


def test_test_sessions_and_scripts_are_ignored_but_kept(memory):
    _said(memory, "my name is Tester McTest", session="live-probe-7")
    _said(memory, "my name is Skipped Person", session="marked")
    memory.event_store.add_event(
        Event.new(source="daise", type=RETRACTED, payload={"skip_session": "marked"}, confidence=1.0)
    )
    for minute in range(4):
        _said(memory, "please call me Scripted while we work on latency", minute=minute)
    found = _quotes(memory, "what is my name?") + _quotes(memory, "what did I ask you to call me?")
    assert "Robin Marsh" in found
    assert not any(name in found for name in ("Tester", "Skipped", "Scripted"))
    assert memory.event_store.count_events(type="agent_query") == len(HISTORY) + 6


def test_secrets_are_not_read_back(memory):
    _said(memory, "the bakery wifi password is hunter2")
    assert "hunter2" not in _quotes(memory, "what did I say about the bakery wifi?")


def test_forgetting_reaches_past_conversations(memory):
    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )
    said = _said(memory, "the garden gate is painted purple", day="2020-01-01")
    assert "purple" in _quotes(memory, "what did I say about the garden gate?")
    reply = daise._grounded_truth_response("forget about the garden gate", session_id="s")["response"]
    assert "no longer bring up" in reply and "stay in the event log" in reply
    assert "purple" not in _quotes(memory, "what did I say about the garden gate?")
    assert memory.event_store.get_event_by_id(said.id).payload["text"] == "the garden gate is painted purple"


def test_new_turns_are_found_at_once_and_the_current_one_is_not(memory):
    assert _quotes(memory, "what did I say about the harbour?") == ""
    event = _said(memory, "the harbour closes at nine")
    assert "closes at nine" in _quotes(memory, "what did I say about the harbour?")
    assert _quotes(memory, "what did I say about the harbour?", exclude_ids={event.id}) == ""


def test_the_prompt_carries_the_quote_or_says_nothing_was_found(memory):
    def prompt(query):
        return memory.build_context(session_id="new", query=query, analysis_mode="standard")["prompt_context"]

    assert "Robin Marsh" in prompt("what is my last name?") and "Sep 12" not in prompt("what is my last name?")
    assert "Sep 12" in prompt("when did I tell you my last name?")
    assert "found nothing about this" in prompt("what did I say about penguins?")
    assert "What you remember" not in prompt("how do airplanes fly?")


@pytest.mark.parametrize(
    ("query", "start", "end"),
    [
        ("what did we discuss in october", "2031-10-01", "2031-11-01"),
        ("what did I say on April 24", "2031-04-24", "2031-04-25"),
        ("what did I say on 24th of April 2030", "2030-04-24", "2030-04-25"),
        ("what did we do yesterday", "2031-12-19", "2031-12-20"),
        ("what did we decide last week", "2031-12-08", "2031-12-15"),
        ("what did we decide last month", "2031-11-01", "2031-12-01"),
        ("what did I say two days ago", "2031-12-18", "2031-12-19"),
    ],
)
def test_dates_in_a_question(query, start, end):
    assert date_range(query, NOW) == (datetime.fromisoformat(start), datetime.fromisoformat(end))


def test_impossible_dates_are_not_dates():
    assert date_range("what did I say on february 31", NOW) is None
    assert date_range("what may I say", NOW) is None
    assert date_range("what did we do 999999999 weeks ago", NOW) is None


def test_templates_step_aside_for_questions_about_the_past():
    assert _displaces_recall("What did I say about your status?", "status")
    assert not _displaces_recall("what is your status?", "status")
    assert not _displaces_recall("do you remember your name?", "identity")
    assert not _displaces_recall("what do you remember about me", "memory_command")
    assert about_the_past("have we talked about boats") and not about_the_past("will you remember that?")


def test_a_work_label_needs_a_message_that_says_so(memory):
    greeting = _said(memory, "the first morning, big day, warm breath", session="s")
    working = _said(memory, "i am working on the greenhouse sensors", session="s")
    for event, topic in ((greeting, "big day"), (working, "greenhouse sensors")):
        memory.persist_workflow_event(
            source="daise", event_type="knowledge_ingested", session_id="s",
            payload={"memory_kind": "active_work_item", "text": f"The operator has been working on {topic}.",
                     "source_event_id": event.id, "session_id": "s"},
        )
    labels = [item["text"] for item in memory.list_global_memories(limit=20) if item["memory_type"] == "active_work_item"]
    assert labels == ["The operator has been working on greenhouse sensors."]
    before = memory.event_store.count_events(type="knowledge_ingested")
    memory.persist_user_turn(session_id="s", correlation_id="c", text="the long evening, quiet house, soft rain")
    assert memory.event_store.count_events(type="knowledge_ingested") == before


def test_summaries_keep_coming_in_a_long_conversation(memory):
    cadence = chat_settings.summary_cadence
    made = 0
    for index in range(cadence * 12):
        memory.persist_user_turn(session_id="long", correlation_id="c", text=f"thought number {index}")
        memory.persist_agent_response(
            session_id="long", correlation_id="c", agent_name="daise", response_text="ok", confidence=1.0
        )
        made += memory.maybe_create_session_summary("long") is not None
    assert made == 12
    latest = memory.event_store.list_events_by_type("session_summary", limit=1)[0]
    source = memory.event_store.get_event_by_id(latest.payload["source_event_ids"][-1])
    assert source.payload["text"] == f"thought number {cadence * 12 - 1}"


def test_an_open_question_with_no_history_is_not_called_a_failed_search(tmp_path):
    empty = ConversationMemoryService(event_store=EventStore(tmp_path / "empty.db"), vector_store=NullVectorStore())
    context = empty.build_context(session_id="new", query="what do you remember about my role?", analysis_mode="standard")
    assert "found nothing" not in context["prompt_context"]


def test_the_section_is_recognised_so_a_command_can_replace_it():
    from blackfong_ecosystem.agents.jarvis_agent import _compact_prompt_context_for_chat

    context = 'What you remember Robin saying to you in past conversations:\n- On May 2 Robin said to you: "hi there"\n\nOperator profile:\n- Active work: sensors'
    kept = _compact_prompt_context_for_chat(context, omitted_sections={"What you remember"})
    assert "hi there" not in kept and "sensors" in kept
    assert "hi there" in _compact_prompt_context_for_chat(context, omitted_sections=set())
