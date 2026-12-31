from __future__ import annotations

import json
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Generator, Optional, Sequence

import httpx
from .cancellation import RequestCancelled, cancellation_resource, raise_if_cancelled

from .config import chat_settings
from .http_clients import client_for
from .ollama_models import filter_model_chain


def fold_turn_notes(messages: Sequence[Dict[str, str]]) -> list[Dict[str, str]]:
    """Move every system message after the first into the final user message.

    Ollama templates such as llama3.2's hoist all system messages to the top of the
    prompt. Notes that change each turn then sit ahead of the history, so the cached
    prefix ends there and the model re-reads the whole conversation (17-30 tokens/s on
    a laptop CPU). Next to the user's text, only the new turn has to be read.
    """
    items = [dict(message) for message in messages]
    if len(items) < 3 or items[-1].get("role") != "user":
        return items
    notes = [str(m.get("content") or "").strip() for m in items[1:-1] if m.get("role") == "system"]
    notes = [note for note in notes if note]
    if not notes:
        return items
    kept = [items[0]] + [m for m in items[1:-1] if m.get("role") != "system"]
    final = items[-1]
    final["content"] = (
        "[Private background, not written by the user. It is not the topic; do not mention it.]\n" + "\n\n".join(notes)
        + "\n[End of background. Reply to this message:]\n\n" + str(final.get("content") or "")
    )
    return [*kept, final]


# The conversation most recently read ahead of time: (base URL, request).
_last_prime: Optional[tuple[str, Dict[str, Any]]] = None
# The read-ahead in progress: (its conversation, its connection).
_running_prime: Optional[tuple[List[Dict[str, str]], Any]] = None
# Reading a whole conversation takes minutes on a laptop CPU. Giving up sooner throws the work away, and
# the next reply then starts from nothing.
PRIME_READ_SECONDS = 300.0


def repeat_last_prime() -> None:
    """Read the latest conversation (again), after something else has used the model."""
    if _last_prime is None:
        return
    global _running_prime
    base_url, payload = _last_prime
    running = None
    try:
        timeout = httpx.Timeout(connect=2.0, read=PRIME_READ_SECONDS, write=10.0, pool=2.0)
        with client_for(base_url, timeout=timeout) as client:
            _running_prime = running = (list(payload["messages"][:-1]), client)
            client.post(f"{base_url}/api/chat", json=payload)
    except Exception:
        pass
    finally:
        if running is not None and _running_prime is running:
            _running_prime = None


def stop_unrelated_prime(messages: Sequence[Dict[str, str]]) -> None:
    """Free the model for a turn from another conversation.

    Reading ahead for this same conversation is work the turn needs anyway, so that is left to finish.
    """
    running = _running_prime
    if running is None or list(messages[:len(running[0])]) == running[0]:
        return
    try:
        running[1].close()
    except Exception:
        pass


def is_chain_retry_error(exc: Exception) -> bool:
    """True when the routing layer should try the next model in the chain."""
    if isinstance(exc, ChatBackendError):
        meta = getattr(exc, "metadata", {}) or {}
        error_type = str(meta.get("error_type") or "")
        if error_type in {"http_404", "model_not_found", "empty_stream", "read_timeout"}:
            return True
        message = str(exc).lower()
        if "404" in message or "not found" in message or "timed out" in message:
            return True
    return False


def is_missing_model_error(exc: Exception) -> bool:
    """Backward-compatible alias."""
    return is_chain_retry_error(exc)


class ChatBackendError(RuntimeError):
    """Raised when a local chat backend cannot produce a response."""

    def __init__(self, message: str, *, metadata: Dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.metadata = metadata or {}


@dataclass
class ChatBackendResult:
    """Normalized chat backend result."""

    text: str
    provider: str
    model: str
    metadata: Dict[str, Any] = field(default_factory=dict)


class BaseChatBackend(ABC):
    """Abstract interface for local chat backends."""

    provider_name = "local"

    @abstractmethod
    def generate(self, messages: Sequence[Dict[str, str]], **options: Any) -> ChatBackendResult:
        raise NotImplementedError


class OllamaChatBackend(BaseChatBackend):
    """Chat backend that talks to a local Ollama server."""

    provider_name = "ollama"

    @staticmethod
    def _verify_response_model(expected: str, reported: Any) -> None:
        if not reported:
            return
        def normalized(name: str) -> str:
            return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"
        if normalized(str(reported)) != normalized(expected):
            raise ChatBackendError(
                "Ollama returned a different model than requested",
                metadata={"error_type": "model_identity_mismatch", "provider": "ollama",
                          "model": expected, "reported_model": str(reported)},
            )

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        keep_alive: str | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        trust_env: bool = True,
    ) -> None:
        self.trust_env = trust_env
        self.base_url = (base_url or chat_settings.ollama_url).rstrip("/")
        self.model = model or chat_settings.ollama_model
        self.timeout = timeout if timeout is not None else chat_settings.ollama_timeout
        self.keep_alive = keep_alive or chat_settings.ollama_keep_alive
        self.num_ctx = num_ctx if num_ctx is not None else chat_settings.ollama_num_ctx
        self.num_predict = num_predict if num_predict is not None else chat_settings.ollama_num_predict

    def generate(self, messages: Sequence[Dict[str, str]], **options: Any) -> ChatBackendResult:
        effective_timeout = float(options.get("timeout") or self.timeout)
        effective_keep_alive = str(options.get("keep_alive") or self.keep_alive)
        effective_num_ctx = int(options.get("num_ctx") or self.num_ctx)
        effective_num_predict = int(options.get("num_predict") or self.num_predict)
        raw_num_gpu = options.get("num_gpu")
        effective_num_gpu = int(raw_num_gpu) if raw_num_gpu is not None else None
        max_attempts = max(1, int(options.get("max_attempts") or 2))
        retry_read_timeout = bool(options.get("retry_read_timeout", True))
        invocation_mode = str(options.get("mode") or "default")
        messages_list = fold_turn_notes(messages) if options.get("fold_turn_notes") else list(messages)
        prompt_chars = sum(len(str(message.get("content", ""))) for message in messages_list)
        approx_prompt_tokens = max(1, prompt_chars // 4) if prompt_chars else 0
        effective_model = str(options.get("model") or self.model)
        payload = {
            "model": effective_model,
            "messages": messages_list,
            "stream": False,
            "keep_alive": effective_keep_alive,
            "options": {
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
            },
        }
        if effective_num_gpu is not None:
            payload["options"]["num_gpu"] = effective_num_gpu
        if options.get("num_thread"):
            payload["options"]["num_thread"] = int(options["num_thread"])
        if "think" in options:
            payload["think"] = bool(options["think"])
        if "temperature" in options:
            payload["options"]["temperature"] = float(options["temperature"])

        timeout = httpx.Timeout(connect=5.0, read=effective_timeout, write=30.0, pool=5.0)
        last_error: Exception | None = None
        attempt_log = []
        wall_started = time.perf_counter()
        data: Dict[str, Any] | None = None

        def failure_metadata(error_type: str, *, timeout_reason: str | None = None) -> Dict[str, Any]:
            return {
                "provider": self.provider_name,
                "model": effective_model,
                "mode": invocation_mode,
                "ollama_attempts": len(attempt_log),
                "attempt_log": attempt_log,
                "wall_time_ms": round((time.perf_counter() - wall_started) * 1000, 2),
                "timeout_s": effective_timeout,
                "timeout_reason": timeout_reason,
                "error_type": error_type,
                "retry_read_timeout": retry_read_timeout,
                "prompt_message_count": len(messages_list),
                "prompt_chars": prompt_chars,
                "approx_prompt_tokens": approx_prompt_tokens,
                "keep_alive": effective_keep_alive,
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
                "num_gpu": effective_num_gpu,
            }

        for attempt in range(max_attempts):
            raise_if_cancelled()
            attempt_started = time.perf_counter()
            try:
                with client_for(self.base_url, timeout=timeout, **({"trust_env": False} if not self.trust_env else {})) as client, cancellation_resource(getattr(client, "close", lambda: None)):
                    response = client.post(f"{self.base_url}/api/chat", json=payload)
                    response.raise_for_status()
                    data = response.json()
                attempt_log.append(
                    {
                        "attempt": attempt + 1,
                        "status": "success",
                        "elapsed_ms": round((time.perf_counter() - attempt_started) * 1000, 2),
                    }
                )
                break
            except httpx.ReadTimeout as exc:  # pragma: no cover - network failure path
                last_error = exc
                attempt_log.append(
                    {
                        "attempt": attempt + 1,
                        "status": "read_timeout",
                        "elapsed_ms": round((time.perf_counter() - attempt_started) * 1000, 2),
                        "timeout_s": effective_timeout,
                    }
                )
                if retry_read_timeout and attempt < max_attempts - 1:
                    time.sleep(0.5)
                    continue
                raise_if_cancelled()
                raise ChatBackendError(
                    f"Ollama request timed out after {effective_timeout:.0f}s for model {effective_model}",
                    metadata=failure_metadata("read_timeout", timeout_reason=f"read_timeout_after_{effective_timeout:.0f}s"),
                ) from exc
            except httpx.HTTPStatusError as exc:  # pragma: no cover - network failure path
                last_error = exc
                detail = exc.response.text.strip()
                status_code = exc.response.status_code
                attempt_log.append(
                    {
                        "attempt": attempt + 1,
                        "status": f"http_{status_code}",
                        "elapsed_ms": round((time.perf_counter() - attempt_started) * 1000, 2),
                    }
                )
                if status_code == 404:
                    raise_if_cancelled()
                    raise ChatBackendError(
                        f"Ollama model not found: {effective_model}",
                        metadata=failure_metadata("model_not_found"),
                    ) from exc
                if attempt < max_attempts - 1 and status_code >= 500:
                    time.sleep(0.5)
                    continue
                raise_if_cancelled()
                raise ChatBackendError(
                    f"Ollama backend returned HTTP {status_code} for model {effective_model}: {detail[:240]}",
                    metadata=failure_metadata(f"http_{status_code}"),
                ) from exc
            except httpx.HTTPError as exc:  # pragma: no cover - network failure path
                last_error = exc
                attempt_log.append(
                    {
                        "attempt": attempt + 1,
                        "status": "http_error",
                        "elapsed_ms": round((time.perf_counter() - attempt_started) * 1000, 2),
                        "error": str(exc)[:240],
                    }
                )
                if attempt < max_attempts - 1:
                    time.sleep(0.5)
                    continue
                raise_if_cancelled()
                raise ChatBackendError(
                    f"Ollama backend unavailable: {exc}",
                    metadata=failure_metadata("http_error"),
                ) from exc
            except RequestCancelled:
                raise
            except Exception as exc:  # pragma: no cover - network failure path
                last_error = exc
                attempt_log.append(
                    {
                        "attempt": attempt + 1,
                        "status": "unexpected_error",
                        "elapsed_ms": round((time.perf_counter() - attempt_started) * 1000, 2),
                        "error": str(exc)[:240],
                    }
                )
                raise_if_cancelled()
                raise ChatBackendError(
                    f"Ollama backend unavailable: {exc}",
                    metadata=failure_metadata("unexpected_error"),
                ) from exc
        else:  # pragma: no cover - defensive fallback
            raise_if_cancelled()
            raise ChatBackendError(
                f"Ollama backend unavailable: {last_error}",
                metadata=failure_metadata("unavailable"),
            )

        data = data or {}
        self._verify_response_model(effective_model, data.get("model"))
        content = (data.get("message") or {}).get("content", "").strip()
        if not content:
            raise_if_cancelled()
            raise ChatBackendError(
                "Ollama backend returned an empty response",
                metadata=failure_metadata("empty_response"),
            )

        wall_time_ms = round((time.perf_counter() - wall_started) * 1000, 2)
        total_duration = data.get("total_duration")
        load_duration = data.get("load_duration")
        return ChatBackendResult(
            text=content,
            provider=self.provider_name,
            model=data.get("model") or effective_model,
            metadata={
                "done": data.get("done"),
                "finish_reason": data.get("done_reason"),
                "response_complete": data.get("done") is True and data.get("done_reason") == "stop",
                "termination": "output_limit" if data.get("done_reason") == "length" else data.get("done_reason"),
                "total_duration": data.get("total_duration"),
                "load_duration": data.get("load_duration"),
                "ollama_total_duration_ms": round(float(total_duration) / 1_000_000, 2) if total_duration else None,
                "load_duration_ms": round(float(load_duration) / 1_000_000, 2) if load_duration else None,
                "prompt_eval_ms": round(float(data["prompt_eval_duration"]) / 1_000_000, 2) if data.get("prompt_eval_duration") is not None else None,
                "generation_ms": round(float(data["eval_duration"]) / 1_000_000, 2) if data.get("eval_duration") is not None else None,
                "eval_count": data.get("eval_count"),
                "prompt_eval_count": data.get("prompt_eval_count"),
                "keep_alive": effective_keep_alive,
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
                "num_gpu": effective_num_gpu,
                "timeout_s": effective_timeout,
                "retry_read_timeout": retry_read_timeout,
                "ollama_attempts": len(attempt_log),
                "attempt_log": attempt_log,
                "wall_time_ms": wall_time_ms,
                "mode": invocation_mode,
                "prompt_message_count": len(messages_list),
                "prompt_chars": prompt_chars,
                "approx_prompt_tokens": approx_prompt_tokens,
            },
        )

    def prime_next_turn(
        self,
        messages: Sequence[Dict[str, str]],
        user_input: str,
        reply: str,
        *,
        keep_history: Optional[int] = None,
        **options: Any,
    ) -> Optional[threading.Thread]:
        """Have Ollama read the finished exchange while the operator reads the reply.

        The next prompt carries this exchange without its private notes, so it is new text to
        the model. Best effort: a failure only means the next turn reads it itself.
        ``keep_history`` is how many messages the next prompt will keep, so the turn that drops the
        oldest ones is read ahead of time too.
        """
        items = list(messages)
        if not options.get("fold_turn_notes") or not items or not str(reply or "").strip():
            return None
        history = [m for m in items[1:-1] if m.get("role") != "system"]
        history += [{"role": "user", "content": user_input}, {"role": "assistant", "content": reply}]
        if keep_history:
            history = history[-keep_history:]
            while history and history[0].get("role") == "assistant":
                history.pop(0)
        conversation = [items[0], *history]
        # Templates open a new assistant turn after the last message; ending on a user message keeps
        # the reply itself closed exactly as the next real prompt will have it.
        conversation.append({"role": "user", "content": "ok"})
        payload_options: Dict[str, Any] = {
            "num_ctx": int(options.get("num_ctx") or self.num_ctx), "num_predict": 1,
        }
        if options.get("num_gpu") is not None:
            payload_options["num_gpu"] = int(options["num_gpu"])
        if options.get("num_thread"):
            payload_options["num_thread"] = int(options["num_thread"])
        payload = {
            "model": options.get("model") or self.model,
            "messages": conversation,
            "stream": False,
            "keep_alive": str(options.get("keep_alive") or self.keep_alive),
            "options": payload_options,
        }
        if "think" in options:
            # Must match the real turn: some templates announce thinking at the top of the prompt,
            # and a different first line makes the model read the whole conversation again.
            payload["think"] = bool(options["think"])

        global _last_prime
        _last_prime = (self.base_url, payload)
        thread = threading.Thread(target=repeat_last_prime, name="ollama-prime", daemon=True)
        thread.start()
        return thread

    def generate_stream(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        on_token: Optional[Callable[[str], None]] = None,
        **options: Any,
    ) -> ChatBackendResult:
        """Stream tokens from Ollama, invoking on_token for each delta."""
        effective_timeout = float(options.get("timeout") or self.timeout)
        effective_keep_alive = str(options.get("keep_alive") or self.keep_alive)
        effective_num_ctx = int(options.get("num_ctx") or self.num_ctx)
        effective_num_predict = int(options.get("num_predict") or self.num_predict)
        raw_num_gpu = options.get("num_gpu")
        effective_num_gpu = int(raw_num_gpu) if raw_num_gpu is not None else None
        invocation_mode = str(options.get("mode") or "stream")
        messages_list = fold_turn_notes(messages) if options.get("fold_turn_notes") else list(messages)
        prompt_chars = sum(len(str(message.get("content", ""))) for message in messages_list)
        approx_prompt_tokens = max(1, prompt_chars // 4) if prompt_chars else 0
        payload = {
            "model": options.get("model") or self.model,
            "messages": messages_list,
            "stream": True,
            "keep_alive": effective_keep_alive,
            "options": {
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
            },
        }
        if effective_num_gpu is not None:
            payload["options"]["num_gpu"] = effective_num_gpu
        if options.get("num_thread"):
            payload["options"]["num_thread"] = int(options["num_thread"])
        if "think" in options:
            payload["think"] = bool(options["think"])
        if "temperature" in options:
            payload["options"]["temperature"] = float(options["temperature"])
        timeout = httpx.Timeout(connect=5.0, read=effective_timeout, write=30.0, pool=5.0)
        stop_unrelated_prime(messages_list)
        wall_started = time.perf_counter()
        parts: list[str] = []
        first_token_ms: float | None = None
        model_name = str(payload["model"])
        final_data: Dict[str, Any] = {}
        def failure_metadata(error_type: str, *, timeout_reason: str | None = None) -> Dict[str, Any]:
            return {
                "provider": self.provider_name,
                "model": model_name,
                "mode": invocation_mode,
                "wall_time_ms": round((time.perf_counter() - wall_started) * 1000, 2),
                "timeout_s": effective_timeout,
                "timeout_reason": timeout_reason,
                "error_type": error_type,
                "prompt_message_count": len(messages_list),
                "prompt_chars": prompt_chars,
                "approx_prompt_tokens": approx_prompt_tokens,
                "keep_alive": effective_keep_alive,
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
                "num_gpu": effective_num_gpu,
                "partial_stream_chars": len("".join(parts)),
            }

        try:
            with client_for(self.base_url, timeout=timeout, **({"trust_env": False} if not self.trust_env else {})) as client, cancellation_resource(getattr(client, "close", lambda: None)):
                with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as response:
                    if response.status_code == 404:
                        raise_if_cancelled()
                        raise ChatBackendError(
                            f"Ollama model not found: {model_name}",
                            metadata=failure_metadata("model_not_found"),
                        )
                    response.raise_for_status()
                    for line in response.iter_lines():
                        raise_if_cancelled()
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except ValueError:
                            continue
                        self._verify_response_model(str(payload["model"]), data.get("model"))
                        final_data = data
                        token = str((data.get("message") or {}).get("content") or "")
                        if token:
                            if first_token_ms is None:
                                first_token_ms = round((time.perf_counter() - wall_started) * 1000, 2)
                            parts.append(token)
                            if on_token is not None:
                                on_token(token)
                        if data.get("done"):
                            model_name = str(data.get("model") or model_name)
        except httpx.ReadTimeout as exc:  # pragma: no cover - network failure path
            raise_if_cancelled()
            raise ChatBackendError(
                f"Ollama request timed out after {effective_timeout:.0f}s for model {model_name}",
                metadata=failure_metadata("read_timeout", timeout_reason=f"read_timeout_after_{effective_timeout:.0f}s"),
            ) from exc
        except httpx.HTTPStatusError as exc:  # pragma: no cover - network failure path
            detail = exc.response.text.strip()
            status_code = exc.response.status_code
            if status_code == 404:
                raise_if_cancelled()
                raise ChatBackendError(
                    f"Ollama model not found: {model_name}",
                    metadata=failure_metadata("model_not_found"),
                ) from exc
            raise_if_cancelled()
            raise ChatBackendError(
                f"Ollama backend returned HTTP {status_code} for model {model_name}: {detail[:240]}",
                metadata=failure_metadata(f"http_{status_code}"),
            ) from exc
        except httpx.HTTPError as exc:  # pragma: no cover - network failure path
            raise_if_cancelled()
            raise ChatBackendError(
                f"Ollama backend unavailable: {exc}",
                metadata=failure_metadata("http_error"),
            ) from exc
        except ChatBackendError:
            raise
        except RequestCancelled:
            raise
        except Exception as exc:  # pragma: no cover - network failure path
            raise_if_cancelled()
            raise ChatBackendError(
                f"Ollama backend unavailable: {exc}",
                metadata=failure_metadata("unexpected_error"),
            ) from exc
        raise_if_cancelled()
        if not final_data.get("done"):
            raise ChatBackendError(
                "Ollama stream ended before provider completion",
                metadata=failure_metadata("incomplete_stream"),
            )
        content = "".join(parts).strip()
        if not content:
            # Some local Ollama builds accept the stream route but return no deltas.
            fallback = self.generate(messages_list, **options)
            metadata = dict(fallback.metadata or {})
            metadata.setdefault("mode", invocation_mode)
            metadata["streamed"] = False
            metadata["stream_fallback"] = "generate"
            metadata["stream_fallback_reason"] = "empty_stream"
            metadata["wall_time_ms"] = round((time.perf_counter() - wall_started) * 1000, 2)
            return ChatBackendResult(
                text=fallback.text,
                provider=fallback.provider,
                model=fallback.model,
                metadata=metadata,
            )
        return ChatBackendResult(
            text=content,
            provider=self.provider_name,
            model=model_name,
            metadata={
                "mode": invocation_mode,
                "streamed": True,
                "first_token_ms": first_token_ms,
                "done": final_data.get("done"),
                "finish_reason": final_data.get("done_reason"),
                "response_complete": final_data.get("done_reason") == "stop",
                "termination": "output_limit" if final_data.get("done_reason") == "length" else final_data.get("done_reason"),
                "total_duration": final_data.get("total_duration"),
                "load_duration": final_data.get("load_duration"),
                "ollama_total_duration_ms": round(float(final_data.get("total_duration")) / 1_000_000, 2) if final_data.get("total_duration") else None,
                "load_duration_ms": round(float(final_data.get("load_duration")) / 1_000_000, 2) if final_data.get("load_duration") else None,
                "prompt_eval_ms": round(float(final_data["prompt_eval_duration"]) / 1_000_000, 2) if final_data.get("prompt_eval_duration") is not None else None,
                "generation_ms": round(float(final_data["eval_duration"]) / 1_000_000, 2) if final_data.get("eval_duration") is not None else None,
                "num_ctx": effective_num_ctx,
                "num_predict": effective_num_predict,
                "num_gpu": effective_num_gpu,
                "eval_count": final_data.get("eval_count"),
                "prompt_eval_count": final_data.get("prompt_eval_count"),
                "wall_time_ms": round((time.perf_counter() - wall_started) * 1000, 2),
            },
        )


# How a failed turn reads, so it can be kept out of the history the model sees.
MODEL_FAILURE_PHRASES = ("my language model took too long", "can't reach my language model", "my language model did not answer")


class HeuristicChatBackend(BaseChatBackend):
    """Stands in when no language model answered. It says so, and never makes up a reply in her name."""

    provider_name = "heuristic"

    def __init__(self, model: str = "fallback-heuristic") -> None:
        self.model = model

    def generate(self, messages: Sequence[Dict[str, str]], **options: Any) -> ChatBackendResult:
        reason = str(options.get("fallback_reason") or options.get("backend_error") or "").strip()
        if "timed out" in reason.lower() or "timeout" in reason.lower():
            text = (
                "Sorry, my language model took too long and I lost that answer. Say it again and I'll try once more. "
                "If it keeps happening, the computer is probably overloaded or running on battery."
            )
        else:
            text = (
                "Sorry, I can't reach my language model right now, so I can't give you a real answer. "
                "Check that Ollama is running, then say that again."
            )
        metadata = dict(options.get("metadata") or {})
        for key in ("backend_error", "fallback_reason", "provider", "model", "backend_health", "primary_backend_metadata"):
            metadata[key] = options.get(key)
        return ChatBackendResult(text=text, provider=self.provider_name, model=self.model, metadata=metadata)


def build_default_chat_backend() -> BaseChatBackend:
    """Build the configured default chat backend."""
    if chat_settings.backend.lower() == "ollama":
        return OllamaChatBackend()
    return HeuristicChatBackend(model=f"{chat_settings.backend}-fallback")


def build_agent_chat_backend(agent_name: str, response_mode: str = "fast") -> BaseChatBackend:
    """Build a chat backend with per-agent model routing and fallbacks."""
    from .model_routing import build_routed_chat_backend, normalize_response_mode

    if chat_settings.backend.lower() == "ollama":
        return build_routed_chat_backend(agent_name, normalize_response_mode(response_mode))
    return HeuristicChatBackend(model=f"{agent_name}-{chat_settings.backend}-fallback")
