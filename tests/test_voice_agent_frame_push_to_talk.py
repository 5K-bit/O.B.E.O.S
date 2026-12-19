from __future__ import annotations

from typing import Any, Dict, Optional

from blackfong_ecosystem.agents.voice_agent import VoiceAgent
from blackfong_ecosystem import unified_orchestrator as uo


def test_frame_double_tap_counts_as_push_to_talk_but_bare_speech_does_not():
    agent = VoiceAgent()

    tapped = agent._authenticate_voice_command("what is the weather", {"push_to_talk": True, "input_origin": "frame"})
    assert tapped["authenticated"] is True
    assert tapped["method"] == "push_to_talk"

    agent.authenticated = False
    assert agent._authenticate_voice_command("what is the weather", {})["authenticated"] is False
    assert agent._authenticate_voice_command("hey daise what time is it")["method"] == "wake_word"


def test_routed_voice_turn_reaches_orchestrator_with_text_modality(monkeypatch):
    calls: list[tuple[str, Any, Dict[str, Any]]] = []

    def fake_process_input(user_input: str, modality: Any = None, context: Optional[Dict[str, Any]] = None):
        calls.append((user_input, modality, dict(context or {})))
        return {"response": "It is sunny.", "confidence": 0.8}

    monkeypatch.setattr(uo.unified_orchestrator, "process_input", fake_process_input)

    result = VoiceAgent()._route_through_orchestrator("what is the weather", {"input_origin": "frame"})

    assert result["response"] == "It is sunny."
    text, modality, context = calls[0]
    assert text == "what is the weather"
    assert modality == uo.InputModality.TEXT
    assert context["voice_input"] is True
