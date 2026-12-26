from __future__ import annotations

import dataclasses

from blackfong_ecosystem.agents import jarvis_agent as ja


def test_reply_char_budget_is_opt_in_and_bounded():
    assert ja._reply_char_budget({}) == 0
    assert ja._reply_char_budget(None) == 0
    assert ja._reply_char_budget({"reply_char_budget": 220}) == 220
    assert ja._reply_char_budget({"reply_char_budget": "220"}) == 220
    assert ja._reply_char_budget({"reply_char_budget": 5}) == 0  # nonsense values ignored
    assert ja._reply_char_budget({"reply_char_budget": "lots"}) == 0


def test_display_budget_caps_generation_only_when_requested():
    agent = ja.JARVISAgent.__new__(ja.JARVISAgent)  # _backend_options needs no instance state

    normal = agent._backend_options({"analysis_mode": "standard"})
    lens = agent._backend_options({"analysis_mode": "standard", "reply_char_budget": 220})

    assert lens["num_predict"] == 73  # 220 // 3
    assert normal["num_predict"] > lens["num_predict"]  # other channels keep D.A.I.S.E's full budget
    assert "model" not in normal  # other channels keep D.A.I.S.E's configured model
    display_only = {"num_predict", "model", "model_fallbacks"}
    assert {k: v for k, v in lens.items() if k not in display_only} == {k: v for k, v in normal.items() if k not in display_only}


def test_display_turns_use_small_model_first_with_daise_model_fallback(monkeypatch):
    monkeypatch.setattr(ja, "chat_settings", dataclasses.replace(ja.chat_settings, display_model="llama3.2:1b"))
    agent = ja.JARVISAgent.__new__(ja.JARVISAgent)

    lens = agent._backend_options({"analysis_mode": "fast", "reply_char_budget": 220})

    assert lens["model"] == "llama3.2:1b"
    assert lens["model_fallbacks"] == [ja.chat_settings.daise_model]


def test_display_model_can_be_disabled(monkeypatch):
    monkeypatch.setattr(ja, "chat_settings", dataclasses.replace(ja.chat_settings, display_model=""))
    agent = ja.JARVISAgent.__new__(ja.JARVISAgent)

    assert "model" not in agent._backend_options({"analysis_mode": "fast", "reply_char_budget": 220})


def test_routing_backend_honours_fallbacks_for_an_explicit_model():
    from blackfong_ecosystem.model_routing import OllamaRoutingChatBackend

    backend = OllamaRoutingChatBackend(model="llama3.2:3b", fallback_models=["qwen2.5-coder:3b"])

    assert backend._model_chain({"model": "llama3.2:1b", "model_fallbacks": ["llama3.2:3b"]}) == ["llama3.2:1b", "llama3.2:3b"]
    assert backend._model_chain({"model": "llama3.2:1b"}) == ["llama3.2:1b"]  # unchanged legacy behaviour
    assert backend._model_chain({}) == ["llama3.2:3b", "qwen2.5-coder:3b"]


def test_lens_prompt_drops_log_noise_but_keeps_memory():
    agent = ja.JARVISAgent.__new__(ja.JARVISAgent)
    memory = {"prompt_context": "Relevant global memory:\n- The boiler code is 4417\n\n"
              "Recent ecosystem events:\n- daise/routing_decision: Routing chose jarvis from 5 candidates."}

    def sent(**extra):
        messages, _ = agent._build_chat_messages("What is the boiler code?", {"memory_context": memory, **extra})
        return "\n".join(m["content"] for m in messages)

    assert "4417" in sent(reply_char_budget=220) and "Routing chose" not in sent(reply_char_budget=220)
    assert "Routing chose" in sent()  # other surfaces are unchanged
