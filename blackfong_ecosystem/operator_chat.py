from __future__ import annotations

import sys
import time
from typing import Any, Dict, List, Optional

from .conversation_memory import ConversationMemoryService, conversation_memory_service
from .operator_session import get_shared_session_id
from .model_routing import normalize_response_mode, resolve_response_mode
from .orchestrator_loader import OrchestratorUnavailable, load_unified_orchestrator
from .session_turn import SessionBusy, session_turn

# A message sent while she is still answering waits its turn instead of being refused.
TURN_WAIT_SECONDS = 180.0


class OperatorChatService:
    """Shared local chat runner for desktop-native surfaces."""

    def __init__(self, *, memory_service: Optional[ConversationMemoryService] = None, orchestrator: Any = None) -> None:
        self.memory_service = memory_service or conversation_memory_service
        self.orchestrator = orchestrator

    def send_message(
        self,
        *,
        message: str,
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        agent_override: Optional[str] = None,
        analysis_mode: str = "standard",
        stream_callback: Optional[Any] = None,
        include_memory: bool = False,
        include_messages: bool = True,
        include_trace: bool = True,
        modality: str = "text",
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        text = str(message or "").strip()
        if not text:
            return {"status": "error", "error": "Message is required"}
        if session_id is None:
            session_id = get_shared_session_id(surface="operator_chat")
        request_id = request_id or self.memory_service.create_correlation_id()
        analysis_mode = normalize_response_mode(
            resolve_response_mode(text, analysis_mode, agent_override=agent_override)
        )
        if self.orchestrator is not None:
            orchestrator = self.orchestrator
            # An injected runtime is already loaded. Importing the global
            # orchestrator here can initialize unrelated services on first send.
            module = sys.modules.get(type(orchestrator).__module__)
            input_modality = self._resolve_input_modality(modality, getattr(module, "InputModality", None))
        else:
            try:
                loaded = load_unified_orchestrator(required=True, instance=True)
            except OrchestratorUnavailable as exc:
                return {"status": "error", "error": str(exc), "session_id": session_id, "request_id": request_id}
            orchestrator = loaded.orchestrator
            input_modality = self._resolve_input_modality(modality, loaded.input_modality)
        progress_events: List[Dict[str, Any]] = []
        reports: List[Dict[str, Any]] = []
        selections: List[Dict[str, Any]] = []

        orchestrator_context = {
            "session_id": session_id,
            "request_id": request_id,
            "agent_override": agent_override,
            "analysis_mode": analysis_mode,
            "response_mode": analysis_mode,
            "progress_callback": lambda event: progress_events.append(dict(event)),
            "agent_report_callback": lambda event: reports.append(dict(event)),
            "agent_selection_callback": lambda event: selections.append(dict(event)),
        }
        orchestrator_context.update(dict(context or {}))
        orchestrator_context["session_id"] = session_id
        orchestrator_context["request_id"] = request_id
        orchestrator_context["analysis_mode"] = analysis_mode
        orchestrator_context["response_mode"] = analysis_mode
        orchestrator_context["input_origin"] = orchestrator_context.get("input_origin") or "operator_chat"
        orchestrator_context["transport"] = orchestrator_context.get("transport") or orchestrator_context["input_origin"]
        orchestrator_context["input_modality"] = str(modality or "text").strip().lower() or "text"
        if stream_callback is not None:
            orchestrator_context["stream_callback"] = stream_callback
        learner = getattr(self.memory_service, "learner", None)
        turn_started_ms = int(time.time() * 1000)
        if learner is not None:
            learner.pause()
        try:
            with session_turn(session_id, wait_seconds=TURN_WAIT_SECONDS):
                result = orchestrator.process_input(
                    text,
                    input_modality,
                    context=orchestrator_context,
                )
        except SessionBusy as exc:
            return {"status": "error", "error": str(exc), "error_type": "session_busy",
                    "session_id": session_id, "request_id": request_id}
        if learner is not None:
            learner.turn_finished(
                session_id=session_id,
                origin=str(orchestrator_context["input_origin"]),
                started_ms=turn_started_ms,
            )
        result = dict(result or {})
        backend_metadata = result.get("backend_metadata")
        backend_metadata = dict(backend_metadata) if isinstance(backend_metadata, dict) else {}
        if backend_metadata:
            result["backend_metadata"] = backend_metadata
        response_path = result.get("response_path") or backend_metadata.get("response_path")
        if response_path:
            result["response_path"] = response_path

        backend_failed = bool(
            result.get("backend_error")
            or str(backend_metadata.get("fallback_mode") or "").strip().lower() in {"preemptive", "reactive"}
            or "fallback" in str(response_path or "").strip().lower()
        )
        selected_agent = str(result.get("selected_agent") or result.get("agent") or agent_override or "daise")
        payload: Dict[str, Any] = {
            "status": "error" if result.get("error") or result.get("backend_error") else "complete",
            "session_id": session_id,
            "request_id": request_id,
            "result": result,
            "analysis_mode": analysis_mode,
            "progress_events": progress_events,
            "reports": reports,
            "selection": selections[-1] if selections else None,
        }
        if payload["status"] == "error":
            payload["error"] = str(result.get("error") or result.get("backend_error"))
            if result.get("error_type"):
                payload["error_type"] = str(result["error_type"])
            if backend_failed:
                # A fallback may be useful for internal diagnosis, but it is
                # not a model reply. Surfaces render any streamed prefix as
                # incomplete and display this error instead of stale prose.
                result["response"] = ""
                result["response_suppressed"] = True
        if include_messages:
            payload["messages"] = self.memory_service.get_session_messages(session_id, limit=80)
        if include_trace:
            payload["trace"] = self.memory_service.get_request_trace(request_id)
        if include_memory:
            payload["memory"] = self.memory_service.build_context(
                session_id=session_id,
                query=text,
                agent_name=selected_agent,
                analysis_mode=analysis_mode,
                request_id=request_id,
            )
        return payload

    @staticmethod
    def _resolve_input_modality(modality: str, input_modality_enum: Any = None) -> Any:
        normalized = str(modality or "text").strip().lower() or "text"
        if input_modality_enum is None:
            return normalized
        attr = {
            "text": "TEXT",
            "voice": "VOICE",
            "audio": "VOICE",
            "speech": "VOICE",
            "vision": "VISION",
            "image": "VISION",
            "photo": "VISION",
            "code": "CODE",
        }.get(normalized, "TEXT")
        return getattr(input_modality_enum, attr, input_modality_enum.TEXT)
