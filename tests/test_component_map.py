"""D.A.I.S.E. answers questions about the system's own parts from one live map."""

import os
import tomllib
from pathlib import Path

import pytest

from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent
from blackfong_ecosystem.component_map import ComponentMap, component_map, _with_subject
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.daise import DAISE
from blackfong_ecosystem.ecosystem_manifest import iter_ecosystem_projects
from blackfong_ecosystem.storage import EventStore, NullVectorStore

REPOSITORY = Path(__file__).resolve().parents[1]
MANIFEST = """
[[projects]]
id = "lamplighter"
path = "Lamp-lighter"
aliases = ["Lamp Lighter", "4000"]
everyday_names = ["4000"]
description = "Watches the harbour lamps and relights them."
offline_capabilities = ["relight_lamps"]
ports = [{ name = "web", port = 7001, protocol = "http", bind = "127.0.0.1" }]
commands = [{ name = "serve", command = "lamplighter serve", mode = "long_running" }]
launch_policy = { approval_required = true, notes = "Never relights in fog." }
[projects.knowledge]
series = "LampLighter"

[[projects]]
id = "foghorn"
path = "Foghorn"
description = "Planned siren for ships."
commands = []

[[parts]]
id = "pier"
name = "the pier"
aliases = ["pier"]
everyday_names = ["pier"]
description = "Where every boat reports in."
"""


@pytest.fixture
def harbour(tmp_path, monkeypatch):
    (tmp_path / "obeos_ecosystem.toml").write_text(MANIFEST, encoding="utf-8")
    folder = tmp_path / "Lamp-lighter"
    (folder / "docs").mkdir(parents=True)
    (folder / "README.md").write_text(
        '<div align="center">\n[Install](#install) · [Wicks](#wicks)\n</div>\n\n# Lamp\n\nTrim the wick on Mondays.\n',
        encoding="utf-8",
    )
    (folder / "secrets.txt").write_text("the wick password is hunter2", encoding="utf-8")
    monkeypatch.setattr(component_map, "root", tmp_path)
    return ComponentMap(tmp_path)


@pytest.fixture
def memory(tmp_path):
    return ConversationMemoryService(event_store=EventStore(tmp_path / "events.db"), vector_store=NullVectorStore())


@pytest.mark.parametrize("question", ["what is LampLighter?", "tell me about lamp lighter", "lamp-lighter's port?"])
def test_a_project_is_found_however_its_name_is_written(harbour, question):
    assert "relights them" in harbour.find(question)["text"]


def test_a_description_says_what_it_is_about(harbour):
    assert "O.B.E.O.S. It watches the harbour lamps" in harbour.find("what is lamplighter?")["text"]
    assert "O.B.E.O.S. Where every boat" in harbour.find("what is the pier?")["text"]
    assert _with_subject("The main desktop app.") == "It is the main desktop app."
    assert _with_subject("PYBUS lessons and labs.") == "PYBUS lessons and labs."
    assert _with_subject("Brass siren for ships.") == "Brass siren for ships."


def test_the_map_is_sent_without_extra_headings_and_answered_steadily():
    agent = object.__new__(JARVISAgent)
    hit = {"id": "component:obeos_ecosystem.toml#LampLighter"}
    assert agent._backend_options({"memory_context": {"knowledge_hits": [hit]}})["temperature"] == 0.2
    ordinary = agent._backend_options({"memory_context": {"knowledge_hits": [{"id": "other"}]}})
    assert ordinary["temperature"] > 0.2, "conversation is livelier than recorded facts"


@pytest.mark.parametrize("question", ["what starts LampLighter?", "how is LampLighter started?"])
def test_every_form_of_start_gets_the_line_about_starting(harbour, question):
    assert "lamplighter serve" in harbour.find(question)["text"]


def test_an_answer_holds_only_the_lines_the_question_needs(harbour):
    text = {
        about: harbour.find(question)["text"]
        for about, question in {
            "what": "what is lamplighter?", "start": "how do I start lamplighter?", "port": "what port is lamplighter on?",
            "approval": "does lamplighter need my approval?", "rest": "tell me about fog and lamplighter",
        }.items()
    }
    assert "7001" not in text["what"] and "lamplighter serve" not in text["what"]
    assert "lamplighter serve" in text["start"] and "needs the operator's approval" in text["start"]
    assert "7001" not in text["start"] and "Never relights in fog" not in text["start"]
    assert "7001" in text["port"] and "lamplighter serve" not in text["port"]
    assert text["approval"].startswith("Does it need the operator's approval? Yes.")
    assert "Never relights in fog" in text["approval"]
    assert "Never relights in fog" in text["rest"], "a word found only in the rest of the entry brings the rest"


def test_a_project_without_commands_is_called_planned(harbour):
    text = harbour.find("can I run foghorn yet?")["text"]
    assert "planned only" in text and "Command" not in text


@pytest.mark.parametrize("question", ["what is 4000?", "how do I start the pier", "what port is the pier on?"])
def test_an_everyday_word_counts_when_it_is_used_as_the_name(harbour, question):
    assert harbour.find(question)


@pytest.mark.parametrize(
    "question",
    [
        "I walked 4000 steps today", "what is 7 times 4000", "a long pier walk sounds nice", "did you like the lamplighter movie",
        "what should I cook tonight?", "which part of the harbour film did you like", "what tools do you have",
        "what should we work on next in obeos?", "which project should I focus on?",
    ],
)
def test_ordinary_questions_get_nothing_from_the_map(harbour, question):
    assert harbour.find(question) is None


def test_the_whole_list_separates_built_from_planned(harbour):
    text = harbour.find("list all the projects in O.B.E.O.S.")["text"]
    assert "Built: LampLighter" in text and "nothing to run yet: foghorn" in text and "the pier" not in text
    assert "the pier" in harbour.find("list all the projects and parts in O.B.E.O.S.")["text"]
    planned = harbour.find("which of our projects are only planned?")["text"]
    assert "foghorn" in planned and "LampLighter" not in planned


def test_a_part_is_found_by_what_it_does(harbour):
    assert harbour.find("which part of obeos relights lamps?")["title"] == "LampLighter"
    assert "The answer is LampLighter." in harbour.find("which part of obeos relights lamps?")["text"]
    assert harbour.find("which project bakes bread?") is None


def test_finer_points_come_from_the_projects_own_documents_only(harbour):
    text = harbour.find("when do I trim the wick in lamplighter?")["text"]
    assert 'Lamp-lighter/README.md' in text and "Mondays" in text
    assert "hunter2" not in text and "#install" not in text


def test_running_right_now_is_never_claimed(harbour):
    assert "has not been checked" in harbour.find("is lamplighter running?")["text"]


def test_an_edited_map_is_used_without_being_fed_again(harbour):
    assert harbour.find("what is foghorn?")
    manifest = harbour.root / "obeos_ecosystem.toml"
    manifest.write_text(MANIFEST.replace("Planned siren", "Brass siren"), encoding="utf-8")
    os.utime(manifest, (1, 1))
    assert "Brass siren" in harbour.find("what is foghorn?")["text"]


def test_a_missing_or_broken_map_is_silence_not_a_crash(harbour):
    (harbour.root / "obeos_ecosystem.toml").write_text("not = [valid", encoding="utf-8")
    assert harbour.find("what is foghorn?") is None
    assert ComponentMap(harbour.root / "nowhere").find("what is foghorn?") is None


def test_chat_is_given_the_map_entry(harbour, memory):
    context = memory.build_context(session_id="s", query="what is lamplighter?", analysis_mode="standard")
    assert "component map" in context["prompt_context"] and "relights them" in context["prompt_context"]
    assert context["citations"][0]["source_path"] == "obeos_ecosystem.toml"
    small_talk = memory.build_context(session_id="s", query="hi there", analysis_mode="standard")
    assert "component map" not in small_talk["prompt_context"]


def test_asking_what_a_part_is_for_is_not_a_question_about_the_mission(harbour, memory):
    daise = DAISE.create_default(
        event_store=memory.event_store, vector_store=memory.vector_store, memory_service=memory
    )
    assert daise._grounded_truth_response("what is the pier in this project for?", session_id="s") is None
    assert daise._grounded_truth_response("what is this project for?", session_id="s")


def test_the_real_map_is_complete_and_unambiguous():
    manifest = tomllib.loads((REPOSITORY / "obeos_ecosystem.toml").read_text(encoding="utf-8"))
    assert all(part.get("id") and part.get("name") and part.get("description") for part in manifest["parts"])
    owners = {}
    for component in ComponentMap(REPOSITORY).components():
        for name in component.names:
            assert owners.setdefault(name, component.id) == component.id, f"{name} means two components"
    # Built-in parts describe, they do not enrol: health checks and launching still cover projects only.
    assert len(iter_ecosystem_projects(REPOSITORY)) == len(manifest["projects"])
