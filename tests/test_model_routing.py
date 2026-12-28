from __future__ import annotations

from blackfong_ecosystem.model_routing import (
    OllamaRoutingChatBackend,
    backend_options_for_context,
    detect_intent,
    model_chain_for_agent,
    normalize_response_mode,
    resolve_response_mode,
    should_use_fast_path,
)


def test_normalize_response_mode_aliases():
    assert normalize_response_mode("quick") == "fast"
    assert normalize_response_mode("fast") == "fast"
    assert normalize_response_mode("standard") == "standard"
    assert normalize_response_mode("deep") == "deep"


def test_casual_chat_uses_fast_path():
    context = {"analysis_mode": "fast"}
    assert should_use_fast_path("hello there", context) is True


def test_coding_intent_disables_fast_path():
    context = {"analysis_mode": "fast"}
    assert should_use_fast_path("review this python function for bugs", context) is False


def test_deep_intent_upgrades_mode():
    assert resolve_response_mode("give me a thorough architecture review", "fast") == "deep"


def test_model_chains():
    fast = model_chain_for_agent("jarvis", "fast")
    deep = model_chain_for_agent("jarvis", "deep")
    coding = model_chain_for_agent("coding", "standard")
    assert fast
    assert deep
    assert coding
    # The fallback answers on a machine that does not have her model.
    assert deep == fast and fast[0] in {"gemma4-heretic:latest", "llama3.2:3b"}


def test_daise_modes_preserve_natural_response_budget():
    budgets = [backend_options_for_context({"analysis_mode": mode}, "jarvis") for mode in ("fast", "standard", "deep")]
    assert all(options["num_predict"] == 1024 for options in budgets)
    assert all(options["num_ctx"] == 8192 for options in budgets)
    assert all(options["think"] is False for options in budgets)
    assert backend_options_for_context({"analysis_mode": "fast"}, "voice")["mode"] == "fast"


def test_a_different_size_of_the_same_model_does_not_count_as_installed():
    from blackfong_ecosystem.ollama_models import filter_model_chain

    assert filter_model_chain(["llama3.2:3b", "gemma3:1b"], installed={"llama3.2:1b", "llama3.2", "gemma3:1b"}) == ["gemma3:1b"]
    assert filter_model_chain(["mine:latest"], installed={"mine:latest", "mine"}) == ["mine:latest"]


def test_disable_chain_fallbacks_returns_primary_only():
    backend = OllamaRoutingChatBackend(model="primary-model", fallback_models=["fallback-a", "fallback-b"])

    chain = backend._model_chain({"disable_chain_fallbacks": True})

    assert chain == ["primary-model"]
