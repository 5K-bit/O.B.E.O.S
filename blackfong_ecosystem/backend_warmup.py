"""Warm local Ollama models during workspace/HUD boot."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Optional, Sequence

import httpx

from .config import chat_settings
from .daise_identity import chat_system_prompt
from .http_clients import client_for
from .model_routing import active_daise_model
from .cancellation import CancellationToken, cancellation_scope, cancellation_resource, raise_if_cancelled, RequestCancelled

logger = logging.getLogger(__name__)


def warm_ollama_model(
    *,
    model: Optional[str] = None,
    keep_alive: Optional[str] = None,
    timeout: float = 45.0,
    operator_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Ping Ollama to load a model into memory."""
    target_model = model or active_daise_model()
    base_url = chat_settings.ollama_url.rstrip("/")
    options = {"num_predict": 1, "num_ctx": chat_settings.daise_num_ctx}
    use_daise_runtime = (
        chat_settings.daise_backend == "ollama"
        and target_model == active_daise_model()
    )
    if use_daise_runtime:
        options.update(chat_settings.daise_load_options())
    target_keep_alive = keep_alive or (
        chat_settings.daise_keep_alive if use_daise_runtime else chat_settings.fast_keep_alive
    )
    messages = [{"role": "user", "content": "hi"}]
    if use_daise_runtime:
        # Read the static instructions now, so the first real turn finds them cached.
        messages.insert(0, {"role": "system", "content": chat_system_prompt(operator_name=operator_name)})
    payload = {
        "model": target_model,
        "messages": messages,
        "stream": False,
        "keep_alive": target_keep_alive,
        "options": options,
    }
    if use_daise_runtime:
        payload["think"] = False  # as her turns send it, or the prompt read here is not the one they reuse
    started = time.perf_counter()
    try:
        with client_for(base_url, timeout=httpx.Timeout(connect=5.0, read=timeout, write=10.0, pool=5.0), trust_env=False) as client, cancellation_resource(client.close):
            raise_if_cancelled()
            response = client.post(f"{base_url}/api/chat", json=payload)
            response.raise_for_status()
            if response.json().get("model") != target_model:
                raise RuntimeError("Warmup endpoint returned a different model")
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "status": "ready",
            "model": target_model,
            "elapsed_ms": elapsed_ms,
            "keep_alive": target_keep_alive,
            "num_gpu": options.get("num_gpu"),
        }
    except RequestCancelled:
        raise
    except Exception as exc:
        logger.debug("Ollama warmup failed for %s: %s", target_model, exc)
        return {
            "status": "error",
            "model": target_model,
            "error": str(exc),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        }


def warm_model_chain(
    models: Optional[Sequence[str]] = None,
    *,
    keep_alive: Optional[str] = None,
    timeout: float = 45.0,
) -> Dict[str, Any]:
    """Warm the fast chat model chain (primary + fallbacks)."""
    chain = list(models or chat_settings.fast_model_chain())
    results: list[Dict[str, Any]] = []
    for model_name in chain[:2]:
        raise_if_cancelled()
        results.append(
            warm_ollama_model(model=model_name, keep_alive=keep_alive, timeout=timeout)
        )
        if results[-1].get("status") == "ready":
            break
    ready = [item for item in results if item.get("status") == "ready"]
    if ready:
        primary = ready[0]
        return {
            "status": "ready",
            "model": primary.get("model"),
            "elapsed_ms": primary.get("elapsed_ms"),
            "keep_alive": primary.get("keep_alive"),
            "warmed_models": [item.get("model") for item in ready],
        }
    return results[-1] if results else {"status": "error", "error": "no models configured"}


def warm_selected_model() -> Dict[str, Any]:
    """Warm exactly the configured conversation lane, never a fallback chain."""
    operator_name = None
    try:
        from .conversation_memory import conversation_memory_service
        operator_name = conversation_memory_service.warm_for_chat() or None
    except RequestCancelled:
        raise
    except Exception as exc:  # The model is still worth warming without memory.
        logger.debug("Memory warmup failed: %s", exc)
    if chat_settings.daise_backend == "llamacpp":
        from .llamacpp_process import wait_for_local_model
        return wait_for_local_model()
    return warm_ollama_model(model=active_daise_model(),
                             timeout=chat_settings.ollama_timeout, operator_name=operator_name)


def selected_model_is_loaded() -> Optional[bool]:
    """Whether Ollama holds her model in memory, or None when Ollama does not answer."""
    base_url = chat_settings.ollama_url.rstrip("/")
    try:
        with client_for(base_url, timeout=5.0) as client:
            response = client.get(f"{base_url}/api/ps")
            response.raise_for_status()
            loaded = {str(item.get("name")) for item in response.json().get("models") or []}
    except Exception:
        return None
    model = active_daise_model()
    return bool(loaded & {model, f"{model}:latest"})


def keep_selected_model_loaded(stopped: threading.Event, *, every_seconds: float = 60.0) -> None:
    """Load her model again when something else unloads it, such as a restart of Ollama."""
    if chat_settings.daise_backend != "ollama" or not chat_settings.daise_keep_alive.startswith("-"):
        return
    while not stopped.wait(every_seconds):
        if selected_model_is_loaded() is False:
            logger.info("daise_model_unloaded reloading=%s", active_daise_model())
            warm_selected_model()


class BackendWarmupWorker:
    """Background Ollama warmup with status callback."""

    def __init__(self, *, on_status: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self._on_status = on_status
        self._cancel = CancellationToken()
        self._thread: Optional[threading.Thread] = None
        self._result: Dict[str, Any] = {"status": "idle"}

    @property
    def result(self) -> Dict[str, Any]:
        return dict(self._result)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._result = {"status": "warming", "message": "Loading the selected D.A.I.S.E. model"}
        if self._on_status is not None:
            self._on_status(self._result)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            with cancellation_scope(self._cancel):
                outcome = warm_selected_model()
        except RequestCancelled:
            return
        except Exception as exc:
            outcome = {"status": "error", "error": str(exc)}
        if self._cancel.cancelled:
            return
        self._result = outcome
        if self._on_status is not None:
            self._on_status(outcome)

    def stop(self, timeout=0):
        self._cancel.cancel()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)
