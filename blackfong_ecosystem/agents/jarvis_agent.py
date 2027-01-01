"""
JARVIS Agent Wrapper

Wraps the local JARVIS assistant to conform to the Agent interface.
Enables JARVIS to participate in the Blackfong multi-agent system.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Dict, List, Optional

from blackfong_ecosystem.agent import Agent, AgentType, ReasoningStep, ReasoningTrace, ToolRequest, ToolStatus
from blackfong_ecosystem.chat_backends import (
    BaseChatBackend,
    ChatBackendError,
    ChatBackendResult,
    HeuristicChatBackend,
    MODEL_FAILURE_PHRASES,
    build_agent_chat_backend,
)
from blackfong_ecosystem.chat_pictures import pictures_for_model
from blackfong_ecosystem.config import chat_settings
from blackfong_ecosystem.daise_identity import (
    chat_system_prompt,
    grounded_answer_message,
    runtime_truth_message,
)
from blackfong_ecosystem.history_budget import CHAT_HISTORY_TOKENS, HISTORY_BLOCK, estimated_tokens, recent_history
from blackfong_ecosystem.conversation_memory import conversation_memory_service
from blackfong_ecosystem.model_routing import (
    backend_options_for_context,
    build_routed_chat_backend,
    model_chain_for_agent,
    normalize_response_mode,
)
from blackfong_ecosystem.event_client import EventClient
from blackfong_ecosystem.tool_dispatcher import ToolDispatcher


# Raw transcript messages kept for quick-mode turns (still token-budgeted).
QUICK_TRANSCRIPT_FLOOR = 6

_PROMPT_CONTEXT_SECTION = re.compile(
    r"^(?P<title>Retrieval profile|What you remember|Bounded retrieval context|Operator profile|"
    r"Conversational stance|Conversation continuity|Specialist continuity|"
    r"Session summaries|Relevant global memory|Recent ecosystem events)(?:(?<=What you remember) [^:]*)?:"
)


# The operator's name is already in the system prompt.
_REPEATED_NAME_LINE = re.compile(
    r'^- (?:Preferred operator name: .*|Address the operator naturally as .*|\[operator_fact\] The operator asked to be called .*'
    r'|Grounded facts:(?: you asked me to call you "[^"]*";?)+)$'
)


# What each kind of background is, said plainly. Inner names such as "[active_work_item]" ended up in replies.
_BACKGROUND_LABELS = (
    ("Bounded retrieval context:", "What you know about O.B.E.O.S.:"),
    ("Operator profile:", "About the person you are talking to:"),
    ("Relevant global memory:", "Memories from earlier conversations:"),
    ("Session summaries:", "Memories of this conversation so far:"),
)


def _label_background(text: str) -> str:
    for inner, plain in _BACKGROUND_LABELS:
        text = re.sub(rf"(?m)^{re.escape(inner)}", plain, text)
    return re.sub(r"(?m)^- \[[a-z_]+\] ", "- ", text)


def _history_limit(context: Dict[str, Any]) -> int:
    """Most history tokens a turn may carry. A deep turn is a choice to wait for a fuller answer."""
    half = int(getattr(chat_settings, "daise_num_ctx", 8192) or 8192) // 2
    mode = normalize_response_mode(context.get("analysis_mode") or context.get("response_mode"))
    return half if mode == "deep" else min(half, CHAT_HISTORY_TOKENS)


def _without_echoes(prompt_context: str, user_input: str) -> str:
    """Drop "shared focus" and "active work" lines that only repeat the message being answered.

    A small model reads its own question back as background and talks about it instead of replying."""
    def words(text: str) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))

    asked = words(user_input)
    kept = []
    for line in prompt_context.splitlines():
        label, _, value = line.partition(": ")
        if label in {"- Active work", "- Current shared focus", "- Ongoing thread"}:
            topics = [topic for topic in value.split("; ") if words(topic) and words(topic) not in asked]
            if not topics:
                continue
            line = f"{label}: {'; '.join(topics)}"
        kept.append(line)
    return "\n".join(kept)


def _answered_by_the_map(memory_context: Dict[str, Any]) -> bool:
    return any(str(hit.get("id") or "").startswith("component:") for hit in memory_context.get("knowledge_hits") or [])


def _reply_char_budget(context: Optional[Dict[str, Any]]) -> int:
    """Opt-in display budget a device can request (Brilliant Frame sends ~220). 0 means unbounded."""
    try:
        budget = int((context or {}).get("reply_char_budget") or 0)
    except (TypeError, ValueError):
        return 0
    return budget if 40 <= budget <= 4000 else 0




def _compact_prompt_context_for_chat(
    prompt_context: str,
    *,
    omitted_sections: set[str],
    compact_grounded_stance: bool = False,
) -> str:
    """Remove repeated guidance while retaining any active-work fact."""
    if not prompt_context:
        return prompt_context
    names_operator = "- Preferred operator name:" in prompt_context

    chunks: List[tuple[Optional[str], List[str]]] = []
    current_title: Optional[str] = None
    current_lines: List[str] = []
    for line in prompt_context.splitlines():
        heading = _PROMPT_CONTEXT_SECTION.match(line)
        if heading:
            if current_lines:
                chunks.append((current_title, current_lines))
            current_title = heading.group("title")
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_lines:
        chunks.append((current_title, current_lines))

    retained: List[str] = []
    for title, lines in chunks:
        if title in omitted_sections or title == "Retrieval profile":
            continue
        lines = [line for line in lines if not (names_operator and _REPEATED_NAME_LINE.match(line))]
        if title and len([line for line in lines if line.strip()]) == 1 and lines[0].rstrip().endswith(":"):
            continue
        if title == "Conversational stance" and compact_grounded_stance:
            current_focus = next(
                (line for line in lines[1:] if line.strip().startswith("- Current shared focus:")),
                None,
            )
            if current_focus:
                retained.extend((lines[0], current_focus))
            continue
        retained.extend(lines)
    return "\n".join(retained).strip()


class JARVISAgent(Agent):
    """
    JARVIS as a standardized Agent.
    
    Implements the Agent interface to allow JARVIS to:
    - Process user queries
    - Invoke tools via the event system
    - Emit reasoning traces
    - Participate in multi-agent coordination
    """
    
    def __init__(
        self,
        event_client: Optional[EventClient] = None,
        event_api_url: str = "http://localhost:8000",
        chat_backend: Optional[BaseChatBackend] = None,
        fallback_backend: Optional[BaseChatBackend] = None,
    ):
        super().__init__(
            name="jarvis",
            agent_type=AgentType.REASONING,
            event_client=event_client,
            event_api_url=event_api_url,
        )
        self.dispatcher = ToolDispatcher(event_client=event_client)
        self.session_id = str(uuid.uuid4())
        self._chat_backend_explicit = chat_backend is not None
        self.chat_backend = chat_backend or build_agent_chat_backend("jarvis")
        self.fallback_backend = fallback_backend or HeuristicChatBackend()
    
    def process(
        self,
        user_input: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Process user input and return a response with reasoning trace.
        
        Args:
            user_input: User's query
            context: Optional context dict
        
        Returns:
            {
                "response": str,
                "reasoning_trace": {...},
                "confidence": float,
                "tools_invoked": [...],
                "trace_event_id": str or None,
            }
        """
        timestamp_ms = int(time.time() * 1000)
        trace = ReasoningTrace(
            agent_name=self.name,
            user_input=user_input,
            timestamp=timestamp_ms,
        )
        
        tools_invoked: List[str] = []
        active_session_id = (context or {}).get("session_id") or self.session_id
        memory_context = (context or {}).get("memory_context", {})
        
        try:
            # Step 1: Parse user input
            step_1 = ReasoningStep(
                step_id="parse",
                action="parse_input",
                input=user_input,
                output={"parsed": True, "intent": "general_query"},
                confidence=0.95,
            )
            trace.steps.append(step_1)

            # Step 2: Record available conversation memory
            step_2 = ReasoningStep(
                step_id="memory_context",
                action="hydrate_conversation_memory",
                input={"session_id": active_session_id},
                output={
                    "session_messages": len(memory_context.get("session_messages", [])),
                    "global_memories": len(memory_context.get("global_memories", [])),
                    "session_summaries": len(memory_context.get("session_summaries", [])),
                    "prompt_metrics": memory_context.get("prompt_metrics", {}),
                },
                confidence=0.92,
            )
            trace.steps.append(step_2)

            # Step 3: Generate response with the local chat backend
            response_text, backend_info = self._generate_response(user_input, context or {})
            response_text, sanitization = self._sanitize_visible_response(response_text, user_input)
            backend_info = dict(backend_info)
            backend_metadata = dict(backend_info.get("metadata") or {})
            backend_metadata.update(sanitization)
            backend_info["metadata"] = backend_metadata
            
            step_3 = ReasoningStep(
                step_id="generate_response",
                action="generate_text_response",
                input={"user_input": user_input},
                output={
                    "response": response_text,
                    "provider": backend_info.get("provider"),
                    "model": backend_info.get("model"),
                    "backend_error": backend_info.get("backend_error"),
                    "metadata": backend_info.get("metadata"),
                },
                confidence=0.0 if backend_info.get("backend_error") else (0.92 if backend_info.get("provider") == "ollama" else 0.68),
            )
            trace.steps.append(step_3)

            trace.final_decision = response_text
            trace.overall_confidence = 0.0 if backend_info.get("backend_error") else (0.92 if backend_info.get("provider") == "ollama" else 0.68)
            
            # Emit reasoning trace as an event
            correlation_id = context.get("correlation_id") if context else None
            trace_event_id = self.emit_reasoning_trace(
                trace=trace,
                session_id=active_session_id,
                correlation_id=correlation_id,
                request_id=context.get("request_id") if context else None,
            )
            
            return {
                "response": response_text,
                "reasoning_trace": trace.to_dict(),
                "confidence": trace.overall_confidence,
                "tools_invoked": tools_invoked,
                "trace_event_id": trace_event_id,
                "task_type": "general_conversation",
                "provider": backend_info.get("provider"),
                "model": backend_info.get("model"),
                "backend_error": backend_info.get("backend_error"),
                "error": backend_info.get("backend_error"),
                "backend_metadata": backend_info.get("metadata"),
                "response_path": (backend_info.get("metadata") or {}).get("response_path") or "unknown",
                "agent": self.name,
            }
        
        except Exception as e:
            return {
                "response": f"Error processing request: {str(e)}",
                "reasoning_trace": trace.to_dict(),
                "confidence": 0.0,
                "tools_invoked": [],
                "trace_event_id": None,
                "error": str(e),
                "agent": self.name,
            }

    def _sanitize_visible_response(self, response_text: str, user_input: str) -> tuple[str, Dict[str, Any]]:
        """Keep internal fallback/source artifacts out of the operator transcript."""
        text = str(response_text or "").strip()
        lowered = text.lower()
        raw_markers = ("[source ", "kind=knowledge_collection", "[page 1]", "raw ocr")
        if any(marker in lowered for marker in raw_markers):
            return (
                "I found local material related to this question, but the retrieved extract was not readable enough to present reliably. Please rephrase the topic or ask me to inspect that collection directly.",
                {"response_sanitized": True, "sanitization_reason": "raw_retrieval_artifact"},
            )
        # These phrases are implementation diagnostics and should not become
        # D.A.I.S.E.'s conversational voice when a backend answer is usable.
        if not any(token in str(user_input or "").lower() for token in ("trace", "diagnos", "fallback", "backend")):
            text = re.sub(
                r"\s*The live model lane missed this turn, so I am answering from bounded local O\.B\.E\.O\.S\. memory and knowledge instead\.?\s*$",
                "",
                text,
                flags=re.IGNORECASE,
            ).strip()
            text = re.sub(r"\s*I still have our recent work around .*?(?=\.|$)", "", text, flags=re.IGNORECASE).strip()
        identity_replacements = (
            "Digital Assistant for Intelligent Systems and Expertise",
            "Distributed Assistant for Innovative Solutions and Expertise",
        )
        if any(phrase.lower() in lowered for phrase in identity_replacements):
            text = re.sub(
                r"Digital Assistant for Intelligent Systems and Expertise|Distributed Assistant for Innovative Solutions and Expertise",
                "Direct Artificial Intelligence System Environment",
                text,
                flags=re.IGNORECASE,
            )
        return text or "I'm here and ready to help. What would you like to work through?", {
            "response_sanitized": text != str(response_text or "").strip(),
            "sanitization_reason": "internal_phrase_cleanup" if text != str(response_text or "").strip() else None,
        }
    
    def _generate_response(self, user_input: str, context: Dict[str, Any]) -> tuple[str, Dict[str, Any]]:
        """Generate a response with the configured local backend and safe fallback."""
        messages, prompt_metrics = self._build_chat_messages(user_input, context)
        generation_mode = self._effective_generation_mode(user_input, context)
        backend_context = dict(context)
        backend_context["analysis_mode"] = generation_mode
        backend_context["response_mode"] = generation_mode
        backend_options = self._backend_options(backend_context)
        requested_mode = normalize_response_mode(context.get("analysis_mode") or context.get("response_mode"))
        chat_backend = self.chat_backend if self._chat_backend_explicit else build_routed_chat_backend("jarvis", generation_mode)
        backend_health = self._resolve_backend_health(context)
        # Past trouble never decides this turn: the model is always asked, with its full time allowance.
        recovery_probe_attempted = str(backend_health.get("state") or "").strip().lower() in {"degraded", "unavailable"}
        backend_chain = self._backend_chain_preview(chat_backend, generation_mode, backend_options)
        generic_fallback_used = False
        try:
            stream_callback = context.get("stream_callback")
            if stream_callback is not None and hasattr(chat_backend, "generate_stream"):
                backend_result = chat_backend.generate_stream(
                    messages,
                    on_token=stream_callback,
                    **backend_options,
                )
            else:
                backend_result = chat_backend.generate(messages, **backend_options)
            backend_error = None
            metadata = dict(backend_result.metadata or {})
            if metadata.get("response_complete") is False or metadata.get("finish_reason") == "length":
                backend_error = "Model response is incomplete: " + str(
                    metadata.get("termination") or metadata.get("finish_reason") or "unknown termination")
                metadata["response_complete"] = False
            metadata.setdefault("response_path", "live_model")
            if stream_callback is not None and hasattr(chat_backend, "prime_next_turn"):
                chat_backend.prime_next_turn(
                    messages, user_input, backend_result.text,
                    keep_history=self._next_history_length(user_input, backend_result.text, context),
                    **backend_options,
                )
            metadata.setdefault("health_forced_fallback", False)
            metadata.setdefault("fallback_trigger", None)
            metadata.setdefault("streamed", bool(stream_callback is not None and metadata.get("streamed") is True))
            metadata.setdefault("backend_health_state_at_request", backend_health.get("state"))
            metadata.setdefault("recovery_probe_attempted", recovery_probe_attempted)
            metadata.setdefault("recovery_probe_succeeded", recovery_probe_attempted and backend_error is None)
            metadata.setdefault("degraded_reason", backend_health.get("degraded_reason"))
            metadata.setdefault("recovery_reason", "live_model_response" if recovery_probe_attempted and backend_error is None else backend_health.get("recovery_reason"))
            metadata.setdefault("timeout_window_seconds", backend_health.get("timeout_window_seconds"))
            metadata.setdefault("live_lane_attempted", True)
            metadata.setdefault("fallback_mode", "none")
        except ChatBackendError as exc:
            bounded_fallback = self._bounded_context_fallback_response(
                user_input=user_input,
                context=context,
                backend_error=str(exc),
                primary_provider=getattr(chat_backend, "provider_name", None),
            )
            generic_fallback_used = bounded_fallback is None
            backend_result = bounded_fallback or self.fallback_backend.generate(
                messages,
                backend_error=str(exc),
                fallback_reason=str(exc),
                provider=getattr(chat_backend, "provider_name", "ollama"),
                model=getattr(chat_backend, "model", None),
                backend_health=backend_health,
                primary_backend_metadata=getattr(exc, "metadata", {}),
            )
            backend_error = str(exc)
            metadata = dict(backend_result.metadata or {})
            metadata.update(
                {
                    "fallback_reason": str(exc),
                    "primary_backend_metadata": getattr(exc, "metadata", {}),
                    "timeout_reason": getattr(exc, "metadata", {}).get("timeout_reason"),
                    "ollama_attempts": getattr(exc, "metadata", {}).get("ollama_attempts", 0),
                    "attempt_log": getattr(exc, "metadata", {}).get("attempt_log", []),
                    "mode": backend_options.get("mode"),
                    "backend_health": backend_health,
                    "response_path": metadata.get("response_path") or "fallback_after_backend_error",
                    "health_forced_fallback": False,
                    "fallback_trigger": (
                        getattr(exc, "metadata", {}).get("timeout_reason")
                        or getattr(exc, "metadata", {}).get("error_type")
                        or "backend_error"
                    ),
                    "model_chain": getattr(exc, "metadata", {}).get("model_chain") or backend_chain,
                    "selected_model": getattr(exc, "metadata", {}).get("selected_model") or getattr(exc, "metadata", {}).get("model"),
                    "effective_timeout_s": getattr(exc, "metadata", {}).get("effective_timeout_s") or getattr(exc, "metadata", {}).get("timeout_s") or backend_options.get("timeout"),
                    "streamed": bool(stream_callback is not None),
                    "backend_health_state_at_request": backend_health.get("state"),
                    "recovery_probe_attempted": recovery_probe_attempted,
                    "recovery_probe_succeeded": False,
                    "degraded_reason": backend_health.get("degraded_reason"),
                    "recovery_reason": backend_health.get("recovery_reason"),
                    "timeout_window_seconds": backend_health.get("timeout_window_seconds"),
                    "live_lane_attempted": True,
                    "fallback_mode": "reactive",
                }
            )

        metadata["prompt_metrics"] = prompt_metrics
        metadata.setdefault("prompt_message_count", prompt_metrics.get("message_count"))
        metadata.setdefault("prompt_chars", prompt_metrics.get("prompt_chars"))
        metadata.setdefault("approx_prompt_tokens", prompt_metrics.get("approx_prompt_tokens"))
        metadata["requested_mode"] = requested_mode
        metadata["generation_mode"] = generation_mode
        if backend_health:
            metadata.setdefault("backend_health", backend_health)
        metadata.setdefault("model_chain", backend_chain)
        metadata.setdefault("selected_model", getattr(backend_result, "model", None))
        metadata.setdefault("effective_timeout_s", backend_options.get("timeout"))
        metadata.setdefault("backend_health_state_at_request", backend_health.get("state"))
        metadata.setdefault("recovery_probe_attempted", False)
        metadata.setdefault("recovery_probe_succeeded", False)
        metadata.setdefault("degraded_reason", backend_health.get("degraded_reason"))
        metadata.setdefault("recovery_reason", backend_health.get("recovery_reason"))
        metadata.setdefault("timeout_window_seconds", backend_health.get("timeout_window_seconds"))
        metadata.setdefault("live_lane_attempted", False)
        metadata.setdefault("fallback_mode", "none")

        return backend_result.text, {
            "provider": (
                getattr(chat_backend, "provider_name", None) or backend_result.provider
            ) if generic_fallback_used else backend_result.provider,
            "model": backend_result.model,
            "metadata": metadata,
            "backend_error": backend_error,
        }

    @staticmethod
    def _next_history_length(user_input: str, reply: str, context: Dict[str, Any]) -> Optional[int]:
        """How many messages the next prompt will keep, so dropping old ones is read ahead of time too."""
        profile = (context.get("memory_context") or {}).get("memory_profile") or {}
        upcoming = [
            *(context.get("_transcript_window") or []),
            {"role": "user", "text": user_input},
            {"role": "assistant", "text": reply},
        ]
        if profile.get("next_transcript_window"):
            # The window counts the operator's next message, which is not history yet.
            upcoming = upcoming[-(int(profile["next_transcript_window"]) - 1):]
        return len(recent_history(upcoming, _history_limit(context), block=HISTORY_BLOCK)) or None

    def _effective_generation_mode(self, user_input: str, context: Dict[str, Any]) -> str:
        """Honor the selected generation lane instead of silently downgrading it."""
        requested_mode = normalize_response_mode(context.get("analysis_mode") or context.get("response_mode"))
        return requested_mode

    @staticmethod
    def _resolve_backend_health(context: Dict[str, Any]) -> Dict[str, Any]:
        memory_context = context.get("memory_context") or {}
        candidate = memory_context.get("backend_health") or context.get("backend_health") or {}
        return dict(candidate) if isinstance(candidate, dict) else {}

    def _grounded_memory_response(self, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        memory_context = context.get("memory_context") or {}
        grounded = memory_context.get("grounded_memory_answer")
        if not isinstance(grounded, dict):
            return None
        answer_text = str(grounded.get("answer") or "").strip()
        if not answer_text:
            return None
        return {
            "answer": answer_text,
            "provider": "conversation_memory",
            "model": "deterministic-memory-grounded",
            "metadata": {
                "grounded_memory": True,
                "kind": grounded.get("kind"),
                "retrieval_profile": grounded.get("retrieval_profile"),
                "timing_ms": grounded.get("timing_ms", {}),
                "evidence_counts": grounded.get("evidence_counts", {}),
                "provenance": list(grounded.get("provenance") or []),
                "response_path": "grounded_memory",
                "model_chain": ["deterministic-memory-grounded"],
                "selected_model": "deterministic-memory-grounded",
                "effective_timeout_s": 0.0,
            },
        }

    def _grounded_knowledge_response(self, context: Dict[str, Any], *, user_input: str) -> Optional[Dict[str, Any]]:
        memory_context = context.get("memory_context") or {}
        grounded = memory_context.get("grounded_knowledge_answer")
        if not isinstance(grounded, dict):
            return None
        answer_text = str(grounded.get("answer") or "").strip()
        if not answer_text:
            return None
        citations = list(memory_context.get("citations") or [])
        lowered = str(user_input or "").strip().lower()
        if (
            self._looks_like_raw_knowledge_dump(answer_text)
            or not self._should_use_grounded_knowledge(lowered, citations)
        ):
            return None
        return {
            "answer": answer_text,
            "provider": "knowledge_librarian",
            "model": "deterministic-collection-grounded",
            "metadata": {
                "grounded_answer": True,
                "collection": grounded.get("collection"),
                "retrieval_profile": grounded.get("retrieval_profile"),
                "compute_used": grounded.get("compute_used"),
                "retrieved_count": grounded.get("retrieved_count"),
                "timing_ms": grounded.get("timing_ms", {}),
                "provenance": list(grounded.get("provenance") or []),
                "response_path": "grounded_knowledge",
                "model_chain": ["deterministic-collection-grounded"],
                "selected_model": "deterministic-collection-grounded",
                "effective_timeout_s": 0.0,
            },
        }

    def _bounded_context_fallback_response(
        self,
        *,
        user_input: str,
        context: Dict[str, Any],
        backend_error: str,
        primary_provider: Optional[str] = None,
    ) -> Optional[ChatBackendResult]:
        memory_context = context.get("memory_context") or {}
        grounded_knowledge = memory_context.get("grounded_knowledge_answer") or {}
        answer = str(grounded_knowledge.get("answer") or "").strip()
        if (
            not answer
            or self._looks_like_raw_knowledge_dump(answer)
            or not self._should_use_grounded_knowledge(str(user_input or "").strip().lower(), list(memory_context.get("citations") or []))
        ):
            return None
        answer = f"My language model did not answer just now, so this is straight from your saved documents:\n\n{answer}"
        return ChatBackendResult(
            text=answer,
            provider=(
                primary_provider
                or getattr(self.chat_backend, "provider_name", None)
                or "ollama"
            ),
            model="bounded-context-grounded",
            metadata={
                "fallback_reason": backend_error,
                "bounded_context_fallback": True,
                "response_path": "bounded_context_fallback",
                "fallback_provider": "heuristic",
                "fallback_model": "bounded-context-grounded",
            },
        )

    @staticmethod
    def _should_use_grounded_knowledge(lowered: str, citations: List[Dict[str, Any]]) -> bool:
        if any(
            token in lowered
            for token in (
                "good evening",
                "good morning",
                "good afternoon",
                "how are you",
                "howre you",
                "are you hungry",
                "are you still there",
                "still there",
                "trace test",
                "runtime status",
                "system status",
                "backend status",
                "which surface",
                "came from",
            )
        ):
            return False
        query_tokens = {
            token
            for token in re.findall(r"[a-z0-9][a-z0-9_.-]+", lowered)
            if token not in {
                "about", "and", "are", "can", "do", "does", "explain", "have", "how",
                "i", "is", "me", "of", "please", "remember", "recall", "tell", "the",
                "this", "to", "what", "we", "who", "with", "you", "your",
            }
        }
        evidence_tokens: set[str] = set()
        for item in citations:
            for field in ("collection", "title", "source_file", "path"):
                value = str(item.get(field) or "").strip().lower()
                evidence_tokens.update(
                    token
                    for token in re.findall(r"[a-z0-9][a-z0-9_.-]+", value)
                    if len(token) >= 3
                )
        # Retrieval is supplementary. A relevant topic must be named in the
        # question before a citation can become the answer.
        return bool(query_tokens & evidence_tokens)

    @staticmethod
    def _looks_like_raw_knowledge_dump(text: str) -> bool:
        normalized = str(text or "").strip().lower()
        if not normalized:
            return False
        return any(
            marker in normalized
            for marker in (
                "kind=knowledge_collection",
                "raw ocr",
                "[page 1]",
                "ufg ",
            )
        )

    @staticmethod
    def _backend_chain_preview(chat_backend: BaseChatBackend, response_mode: str, options: Dict[str, Any]) -> List[str]:
        override = options.get("model")
        if override:
            return [str(override)]
        primary = str(getattr(chat_backend, "model", "") or "").strip()
        fallback_models = [
            str(item).strip()
            for item in getattr(chat_backend, "fallback_models", [])
            if str(item).strip()
        ]
        if options.get("disable_chain_fallbacks"):
            return [primary] if primary else []
        if primary:
            return [primary, *[item for item in fallback_models if item != primary]]
        return model_chain_for_agent("jarvis", response_mode)

    def _backend_options(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Choose bounded backend behavior for fast/standard/deep response modes."""
        options = backend_options_for_context(context, "jarvis")
        if _answered_by_the_map(context.get("memory_context") or {}):
            # Recorded facts, not a conversation: at Ollama's default the small model sometimes ignores them.
            options["temperature"] = 0.2
        if context.get("picture_paths"):
            # The backup models cannot see, and would describe a picture they were never shown.
            options["disable_chain_fallbacks"] = True
        budget = _reply_char_budget(context)
        if budget:
            # Opt-in device display budget (e.g. Brilliant Frame lens, ~220 chars). Generating 2048
            # tokens on a CPU-only host takes minutes for text the display would cut anyway.
            # ~4 chars/token plus headroom so the model can finish its sentence.
            cap = max(48, budget // 3)
            options["num_predict"] = min(int(options.get("num_predict") or cap), cap)
            display_model = str(getattr(chat_settings, "display_model", "") or "").strip()
            if display_model and not options.get("model"):
                options["model"] = display_model
                options["model_fallbacks"] = [chat_settings.daise_model]
        return options

    def _build_chat_messages(self, user_input: str, context: Dict[str, Any]) -> tuple[List[Dict[str, str]], Dict[str, Any]]:
        """Build a chat transcript for the local model backend."""
        memory_context = context.get("memory_context", {})
        session_messages = [message for message in memory_context.get("session_messages", [])
                            if message.get("prompt_eligible", True)]
        prompt_context = memory_context.get("prompt_context", "")
        grounded_conversation = memory_context.get("grounded_conversation_answer") or {}
        prompt_mode = str(memory_context.get("prompt_mode") or memory_context.get("memory_profile", {}).get("prompt_mode") or "standard")
        agent_override = context.get("agent_override")
        # Quick turns still need the last few exchanges to resolve terse follow-ups.
        transcript_messages = self._sanitize_session_messages(
            session_messages[-QUICK_TRANSCRIPT_FLOOR:] if prompt_mode.startswith("quick") else session_messages,
            current_input=user_input,
        )
        # The templated "overall situation" answer is for when no model is available. Shown to the model it
        # turned "steak or chicken?" into a report on HUD notifications, so only its kind is used here.
        guidance_text = ""
        guidance_kind = str(grounded_conversation.get("kind") or "").strip()
        # With the real exchange in the transcript, a templated recap of it is redundant and often
        # garbled, and verified facts for this turn already answer what the template would.
        has_history = any(
            str(message.get("role") or "") == "assistant" and str(message.get("text") or "").strip()
            for message in transcript_messages
        )
        prompt_context = _without_echoes(prompt_context, user_input)
        if has_history:
            prompt_context = re.sub(r"(?m)^- Last stable assistant context:.*\n?", "", prompt_context)
            prompt_context = re.sub(r"(?m)^Conversation continuity:\n(?=\n|\Z)", "", prompt_context)
        compact_stance = False
        if (has_history and guidance_kind == "followup") or str(
            (context.get("runtime_truth") or {}).get("response") or ""
        ).strip():
            guidance_text = ""
        add_followup_guidance = self._should_add_followup_continuity_guidance(
            user_input=user_input,
            prompt_context=prompt_context,
            guidance_kind=guidance_kind,
        )
        # Advice about how to talk belongs in the system prompt; next to the message it becomes the subject.
        omitted_prompt_sections: set[str] = {"Conversational stance"}
        if has_history:
            # Clipped recaps of messages she can already read in full.
            omitted_prompt_sections.update({"Session summaries", "Conversation continuity"})
        if _reply_char_budget(context):
            # On a lens these only echo the question and the hub's own log lines, at ~5 s of reading per
            # turn on this CPU. Memory, verified facts and the real exchange still reach the model.
            omitted_prompt_sections.update(
                {"Recent ecosystem events", "Conversational stance", "Conversation continuity"}
            )
        compacted_prompt_sections: set[str] = set()
        if add_followup_guidance:
            omitted_prompt_sections.update({"Conversation continuity", "Specialist continuity"})
        if (has_history and guidance_kind == "followup") or str(
            (context.get("runtime_truth") or {}).get("response") or ""
        ).strip():
            # The exchange above, or the verified fact, is the answer. Stored topics that merely
            # share a word with a terse question pull a small model off it.
            omitted_prompt_sections.update(
                {"Relevant global memory", "Session summaries", "Bounded retrieval context"}
            )
        if memory_context.get("learned_memories") or any(
            str(hit.get("id") or "").startswith("project-doc:") for hit in memory_context.get("knowledge_hits") or []
        ):
            # The operator's own words or the project's document answer this; older topics only dilute them.
            omitted_prompt_sections.update(
                {"Relevant global memory", "Session summaries", "Conversational stance", "Conversation continuity"}
            )
            guidance_text = ""
        from_the_map = _answered_by_the_map(memory_context)
        if from_the_map:
            omitted_prompt_sections.add("Conversational stance")  # advice for broad questions; the map has the answer
        if str((context.get("runtime_truth") or {}).get("kind") or "") == "memory_command":
            omitted_prompt_sections.add("What you remember")  # the command's result already lists them
        if compact_stance and "Conversational stance:" in prompt_context:
            compacted_prompt_sections.add("Conversational stance")
        chat_prompt_context = _compact_prompt_context_for_chat(
            prompt_context,
            omitted_sections=omitted_prompt_sections,
            compact_grounded_stance=compact_stance,
        )

        operator_name = re.search(r"(?m)^- Preferred operator name: (?P<name>.+)$", prompt_context)
        visible_name = None
        if agent_override:
            visible_name = "D.A.I.S.E" if str(agent_override).strip().lower() in {"daise", "jarvis"} else str(agent_override)
        system_prompt = chat_system_prompt(
            _reply_char_budget(context),
            visible_name,
            operator_name.group("name").strip().rstrip(".") if operator_name else None,
        )

        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if chat_prompt_context:
            messages.append(
                {
                    "role": "system",
                    # The map's text introduces itself, and every heading takes her time to read.
                    "content": chat_prompt_context.removeprefix("Bounded retrieval context:\n") if from_the_map
                    else _label_background(chat_prompt_context),
                }
            )
        if isinstance(grounded_conversation, dict):
            if guidance_text:
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            "Broad conversational grounding for this turn:\n"
                            f"{guidance_text}"
                        ),
                    }
                )
            if add_followup_guidance:
                continuity_match = re.search(
                    r"Conversation continuity:\n(?P<body>.+?)(?:\n\n|\Z)",
                    prompt_context,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                continuity_body = " ".join(str((continuity_match.group("body") if continuity_match else "") or "").split()).strip()
                if continuity_body and not has_history:
                    messages.append(
                        {
                            "role": "system",
                            "content": (
                                "Follow-up continuity for this turn:\n"
                                f"{continuity_body}\n"
                                "The user is continuing this thread."
                            ),
                        }
                    )
                specialist_match = re.search(
                    r"Specialist continuity:\n(?P<body>.+?)(?:\n\n|\Z)",
                    prompt_context,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                specialist_body = " ".join(str((specialist_match.group("body") if specialist_match else "") or "").split()).strip()
                if specialist_body:
                    messages.append(
                        {
                            "role": "system",
                            "content": (
                                "Active specialist lane for this turn:\n"
                                f"{specialist_body}"
                            ),
                        }
                    )

        # Deterministic answers and runtime facts are evidence for the model's own reply.
        if context.get("allow_deterministic_evidence", True) is not False:
            quoted = "What you remember " in prompt_context
            grounded_memory = self._grounded_memory_response(context)
            if quoted and (grounded_memory or {}).get("metadata", {}).get("kind") != "session":
                grounded_memory = None  # a template recap only competes with what they really said
            for label, grounded in (
                ("Memory-backed answer", grounded_memory),
                ("Knowledge-collection answer", self._grounded_knowledge_response(context, user_input=user_input)),
            ):
                evidence_message = grounded_answer_message(label, grounded)
                if evidence_message is not None:
                    messages.append(evidence_message)
            truth_message = runtime_truth_message(context.get("runtime_truth"))
            if truth_message is not None:
                messages.append(truth_message)

        context_capacity = int(getattr(chat_settings, "daise_num_ctx", 8192) or 8192)
        output_reserve = int(getattr(chat_settings, "daise_num_predict", 1024) or 1024)
        reserved = sum(estimated_tokens(item["content"]) for item in messages)
        history_budget = max(0, min(
            _history_limit(context),
            context_capacity - output_reserve - reserved - estimated_tokens(user_input) - 256,
        ))
        if transcript_messages and str(transcript_messages[-1].get("text", "")).strip() == user_input and transcript_messages[-1].get("role") == "user":
            transcript_messages = transcript_messages[:-1]
        context["_transcript_window"] = transcript_messages
        transcript_messages = recent_history(transcript_messages, history_budget, block=HISTORY_BLOCK)
        history = []
        for message in transcript_messages:
            role = message.get("role", "user")
            content = str(message.get("text", "")).strip()
            if not content:
                continue
            if role not in {"user", "assistant", "system"}:
                role = "user"
            history.append({"role": role, "content": content})
        if history and history[-1] == {"role": "user", "content": user_input}:
            history.pop()
        # Keep stable history ahead of changing retrieval evidence so local
        # providers can reuse the conversation prefix between turns.
        messages[1:1] = history

        if not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != user_input:
            messages.append({"role": "user", "content": user_input})
        if context.get("picture_paths"):
            messages[-1]["images"] = pictures_for_model(context["picture_paths"])

        prompt_chars = sum(len(message.get("content", "")) for message in messages)
        memory_prompt_metrics = dict(memory_context.get("prompt_metrics") or {})
        prompt_metrics = {
            **memory_prompt_metrics,
            "prompt_mode": prompt_mode,
            "message_count": len(messages),
            "prompt_chars": prompt_chars,
            "approx_prompt_tokens": max(1, prompt_chars // 4) if prompt_chars else 0,
            "system_prompt_chars": len(system_prompt),
            "memory_prompt_chars": len(chat_prompt_context),
            "memory_prompt_chars_before_deduplication": len(prompt_context),
            "prompt_context_sections_deduplicated": sorted(omitted_prompt_sections),
            "prompt_context_sections_compacted": sorted(compacted_prompt_sections),
            "grounded_conversation_guidance": bool(str((grounded_conversation or {}).get("answer") or "").strip()),
            "followup_continuity_guidance": bool(
                add_followup_guidance
                and "Conversation continuity:" in str(prompt_context or "")
            ),
            "specialist_continuity_guidance": bool(
                add_followup_guidance
                and "Specialist continuity:" in str(prompt_context or "")
            ),
            "raw_session_messages_included": len(transcript_messages),
        }
        return messages, prompt_metrics

    def _should_add_followup_continuity_guidance(
        self,
        *,
        user_input: str,
        prompt_context: str,
        guidance_kind: str,
    ) -> bool:
        if not prompt_context:
            return False
        if str(guidance_kind or "").strip().lower() == "followup":
            return True
        continuity_flags = conversation_memory_service._conversational_followup_flags(str(user_input or ""))
        compact_tokens = set(continuity_flags.get("tokens") or set())
        if not compact_tokens:
            return False
        return bool(
            (
                continuity_flags.get("short_scope_followup")
                or continuity_flags.get("environment_followup")
                or continuity_flags.get("ultra_short_followup")
            )
            and (
                "Conversation continuity:" in prompt_context
                or "Specialist continuity:" in prompt_context
            )
        )

    def _sanitize_session_messages(self, messages: List[Dict[str, Any]], *, current_input: str) -> List[Dict[str, Any]]:
        sanitized: List[Dict[str, Any]] = []
        lowered_current = str(current_input or "").strip().lower()
        skip_user_texts: set[str] = set()
        for message in messages:
            role = str(message.get("role") or "user").strip().lower()
            text = str(message.get("text") or "").strip()
            if not text:
                continue
            lowered = text.lower()
            if role == "assistant":
                harmful_patterns = (
                    *MODEL_FAILURE_PHRASES,
                    "error processing request:",
                    "primary ollama response did not complete",
                    "using the local fallback path",
                    "local o.b.e.o.s. memory and stored knowledge while the live model lane recovers",
                    "digital assistant for intelligent systems and expertise",
                    "legacy alias",
                    "compatibility reasons",
                )
                if any(pattern in lowered for pattern in harmful_patterns):
                    if sanitized and str(sanitized[-1].get("role") or "").strip().lower() == "user":
                        previous_user = str(sanitized[-1].get("text") or "").strip().lower()
                        if previous_user != lowered_current:
                            skip_user_texts.add(previous_user)
                            sanitized.pop()
                    continue
            if role == "user" and lowered in skip_user_texts and lowered != lowered_current:
                continue
            sanitized.append(message)
        return sanitized
    
    def invoke_tool_explicit(
        self,
        tool_name: str,
        action: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Explicitly invoke a tool and return the result.
        
        Args:
            tool_name: Service name
            action: Action on that service
            params: Parameters for the action
        
        Returns:
            Result dict or error
        """
        request = ToolRequest(
            request_id=str(uuid.uuid4()),
            tool_name=tool_name,
            action=action,
            params=params,
            context={"agent": self.name},
        )
        
        response = self.dispatcher.dispatch(request)
        
        return {
            "success": response.success,
            "result": response.result,
            "error": response.error,
            "status": response.status.value,
        }
