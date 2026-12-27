from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from blackfong_ecosystem.frame_bridge import (
    FrameBridgeService,
    FrameHubClient,
    build_frame_device_report,
    build_frame_imu_payload,
    build_frame_tap_payload,
    compact_frame_text,
    frame_imu_gesture,
    frame_lua_app_path,
)
from blackfong_ecosystem.conversation_memory import ConversationMemoryService
from blackfong_ecosystem.operator_chat import OperatorChatService
from blackfong_ecosystem.storage import EventStore, NullVectorStore


class FakeTransport:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.lua_path: Optional[Path] = None
        self.connected = False

    async def connect(self, *, name: Optional[str] = None) -> Dict[str, Any]:
        self.connected = True
        return {
            "connected_name": name or "Frame Test",
            "battery_percent": 88.0,
            "firmware_version": "test-fw",
            "git_tag": "test-tag",
        }

    async def bootstrap_app(self, lua_path: Path) -> None:
        self.lua_path = lua_path

    async def disconnect(self) -> None:
        self.connected = False

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def subscribe_taps(self) -> asyncio.Queue[Any]:
        return asyncio.Queue()

    async def unsubscribe_taps(self) -> None:
        return None

    async def subscribe_imu(self) -> asyncio.Queue[Any]:
        return asyncio.Queue()

    async def unsubscribe_imu(self) -> None:
        return None

    async def request_photo(self, *, resolution: int = 720, timeout_s: float = 12.0) -> bytes:
        return b"\xff\xd8frame-photo\xff\xd9"

    async def collect_audio_phrase(self, *, timeout_s: float = 8.0, on_started=None) -> bytes:
        if on_started is not None:
            await on_started()
        return b""


class FakeHub(FrameHubClient):
    def __init__(self) -> None:
        self.reports: list[tuple[str, Dict[str, Any]]] = []
        self.events: list[tuple[str, Dict[str, Any]]] = []
        self.gestures: list[Dict[str, Any]] = []
        self.sensor_modes: list[tuple[str, bool, str]] = []
        self.chats: list[tuple[str, str, Dict[str, Any]]] = []

    async def post_device_report(self, device_id: str, report: Dict[str, Any]) -> Dict[str, Any]:
        self.reports.append((device_id, report))
        return {"status": "ok", "device": report}

    async def post_frame_event(
        self,
        event_type: str,
        payload: Dict[str, Any],
        *,
        confidence: float = 0.9,
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> Dict[str, Any]:
        self.events.append((event_type, payload))
        return {"status": "ok", "event": {"type": event_type, "payload": payload}}

    async def post_gesture(self, gesture: Dict[str, Any]) -> Dict[str, Any]:
        self.gestures.append(gesture)
        return {"status": "ok", "gesture": gesture}

    async def set_sensor_mode(self, device_id: str, *, active: bool, mode: str, consent: Dict[str, Any]) -> Dict[str, Any]:
        self.sensor_modes.append((device_id, active, mode))
        return {"status": "ok"}

    async def post_chat(self, message: str, *, modality: str, context: Dict[str, Any]) -> Dict[str, Any]:
        self.chats.append((message, modality, context))
        return {"status": "complete", "result": {"response": "Frame answer"}}

    async def status_card(self) -> Dict[str, Any]:
        return {"title": "O.B.E.O.S", "body": "Health: online\nDouble tap: talk"}

    async def iter_live_events(self) -> AsyncIterator[Dict[str, Any]]:
        if False:
            yield {}


def test_frame_payload_helpers_are_bounded_and_mapped():
    assert frame_lua_app_path().exists()
    assert "..." in compact_frame_text("x" * 300, max_chars=50)

    tap = build_frame_tap_payload(3, device_id="frame")
    assert tap["intent"] == "look_and_ask"
    assert tap["provenance"]["source"] == "frame"

    imu = build_frame_imu_payload(pitch=24, roll=2, heading=0)
    assert imu["gesture"]["action"] == "zoom"
    assert frame_imu_gesture(pitch=0, roll=28)["action"] == "rotate"

    report = build_frame_device_report(battery_percent=91)
    assert report["role"] == "wearable_frame"
    assert report["sensors"]["camera"]["active"] is False
    assert "thoughtglass_gestures" in report["capabilities"]


def test_frame_bridge_connect_reports_and_displays_ready():
    hub = FakeHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    report = asyncio.run(service.connect())

    assert report["health"]["battery_percent"] == 88.0
    assert hub.reports[0][0] == "frame"
    assert transport.lua_path == frame_lua_app_path()
    assert transport.texts[-1].startswith("O.B.E.O.S")
    assert hub.events[-1][0] == "frame_display_update"


def test_frame_bridge_maps_single_tap_to_status_and_imu_to_gesture():
    hub = FakeHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    tap = asyncio.run(service.handle_tap(1))
    imu = asyncio.run(service.handle_imu({"pitch": 0, "roll": 30, "heading": 0}))

    assert tap["intent"] == "status_card"
    assert transport.texts[-1].startswith("O.B.E.O.S")
    assert ("frame_tap_event", tap) in hub.events
    assert imu["gesture"]["action"] == "rotate"
    assert hub.gestures[-1]["action"] == "rotate"


def test_frame_bridge_double_tap_uses_consent_gated_audio_lane():
    hub = FakeHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    asyncio.run(service.handle_tap(2))

    assert ("frame", True, "tap_to_talk") in hub.sensor_modes
    assert ("frame", False, "tap_to_talk") in hub.sensor_modes
    event_types = [event_type for event_type, _payload in hub.events]
    assert "frame_tap_event" in event_types
    assert "audio_sensor_observation" in event_types
    assert transport.texts[-1].startswith("D.A.I.S.E")


def test_frame_bridge_slow_daise_reply_does_not_tear_down_the_link():
    class SlowHub(FakeHub):
        async def post_chat(self, message: str, *, modality: str, context: Dict[str, Any]) -> Dict[str, Any]:
            raise TimeoutError("D.A.I.S.E took too long")

    class TapTransport(FakeTransport):
        async def subscribe_taps(self) -> asyncio.Queue[Any]:
            queue: asyncio.Queue[Any] = asyncio.Queue()
            queue.put_nowait(3)  # look-and-ask -> post_chat times out
            queue.put_nowait(1)  # the next tap must still be handled
            return queue

    hub = SlowHub()
    transport = TapTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    async def _run() -> None:
        task = asyncio.create_task(service._tap_loop())
        await asyncio.sleep(0.2)
        assert not task.done(), "tap loop must survive a failed hub turn"
        task.cancel()

    asyncio.run(_run())

    assert any("Hub busy: TimeoutError" in text for text in transport.texts)
    assert [p["tap_count"] for t, p in hub.events if t == "frame_tap_event"] == [3, 1]


def test_frame_bridge_survives_hub_restart_without_dropping_the_glasses():
    class RestartingHub(FakeHub):
        def __init__(self) -> None:
            super().__init__()
            self.stream_attempts = 0

        async def iter_live_events(self) -> AsyncIterator[Dict[str, Any]]:
            self.stream_attempts += 1
            if self.stream_attempts == 1:
                raise ConnectionError("hub restarted")  # httpx.ReadError in real life
            yield {"event": "chat_complete", "data": {"result": {"response": "back online"}}}

        async def post_device_report(self, device_id: str, report: Dict[str, Any]) -> Dict[str, Any]:
            raise ConnectionError("hub restarting")

    hub = RestartingHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport, heartbeat_interval_s=0.01)

    async def _run() -> None:
        stream = asyncio.create_task(service._live_stream_loop(retry_s=0.01))
        beat = asyncio.create_task(service._heartbeat_loop())
        await asyncio.sleep(0.2)
        assert not stream.done() and not beat.done(), "hub hiccups must not end run()"
        stream.cancel()
        beat.cancel()

    asyncio.run(_run())

    assert hub.stream_attempts >= 2
    assert any("back online" in text for text in transport.texts)


def test_frame_tap_to_talk_sends_transcript_as_fast_text_with_lens_budget():
    class TalkingTransport(FakeTransport):
        async def collect_audio_phrase(self, *, timeout_s: float = 8.0, on_started=None) -> bytes:
            if on_started is not None:
                await on_started()
            return b"\x00\x01" * 400

    hub = FakeHub()
    service = FrameBridgeService(hub=hub, transport=TalkingTransport())

    async def fake_transcribe(_pcm: bytes) -> str:
        return "what time is it"

    service._transcribe_audio = fake_transcribe  # type: ignore[method-assign]
    asyncio.run(service.handle_tap(2))

    message, modality, context = hub.chats[-1]
    assert message == "what time is it"
    assert modality == "text"  # not "voice": avoids the voice agent's second orchestrator pass + PC TTS
    assert context["push_to_talk"] is True
    assert context["analysis_mode"] == "fast"
    assert context["reply_char_budget"] == 220


def test_frame_reply_stays_on_lens_through_stray_taps_and_is_not_shown_twice():
    hub = FakeHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    async def _turn() -> None:
        await service.handle_tap(3)  # look-and-ask -> "Frame answer"
        shown = len(transport.texts)
        # the hub echoes the same reply on the live feed: must not be re-sent
        await service._handle_live_event({"event": "chat_complete", "data": {"result": {"response": "Frame answer"}}})
        assert len(transport.texts) == shown
        # stray single taps right after the reply keep the reply up instead of the status card
        await service.handle_tap(1)
        await service.handle_tap(1)

    asyncio.run(_turn())

    assert transport.texts[-1] == "D.A.I.S.E\nFrame answer"
    assert not any(t.startswith("O.B.E.O.S\nHealth") for t in transport.texts)


def test_frame_reply_is_drawn_once_when_live_feed_beats_the_chat_response():
    hub = FakeHub()
    transport = FakeTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    async def _race() -> None:
        # chat_complete arrives on the SSE feed before our own POST returns the same reply
        await service._handle_live_event({"event": "chat_complete", "data": {"result": {"response": "It's 3:11 PM."}}})
        await service.show_reply("It's 3:11 PM.")
        await service.show_reply("A different answer")

    asyncio.run(_race())

    assert transport.texts.count("D.A.I.S.E\nIt's 3:11 PM.") == 1
    assert transport.texts[-1] == "D.A.I.S.E\nA different answer"


def _tone(seconds, level):
    import math
    import struct

    return b"".join(struct.pack("<h", int(level * math.sin(i * 0.6))) for i in range(int(seconds * 8000)))


def _fed(endpointer, pcm):
    """Seconds of audio consumed before the endpointer says the operator finished (None = never)."""
    for i in range(0, len(pcm), 240):
        if endpointer.feed(pcm[i:i + 240]):
            return (i + 240) / 16000
    return None


def test_recording_stops_soon_after_speech_ends_and_not_before_it_starts():
    from blackfong_ecosystem.frame_bridge import SpeechEndpointer

    question = _tone(1.5, 5) + _tone(1.0, 900) + _tone(0.5, 5) + _tone(1.0, 900) + _tone(4.0, 5)
    stopped = _fed(SpeechEndpointer(), question)  # pauses mid-sentence; speech ends at 4.0 s
    assert 4.9 <= stopped <= 5.2
    assert _fed(SpeechEndpointer(), _tone(8.0, 5)) is None  # silence: wait for the time cap


def test_greeting_is_dropped_but_questions_about_blackfong_survive():
    from blackfong_ecosystem.frame_bridge import strip_greeting

    assert strip_greeting("Hey Blackfong, how does a heat pump work?") == "how does a heat pump work?"
    assert strip_greeting("Hey D.A.I.S.E. what time is it?") == "what time is it?"
    assert strip_greeting("Daisy, tell me a joke.") == "tell me a joke."
    for kept in ("Is Blackfong online?", "Blackfong is slow today.", "Hey Blackfong", "Hello, what day is it?"):
        assert strip_greeting(kept) == kept


def test_hub_client_reuses_one_connection_pool():
    from blackfong_ecosystem.frame_bridge import HttpFrameHubClient

    client = HttpFrameHubClient(hub_url="http://127.0.0.1:9")

    async def _twice():
        first, second = client._http(), client._http()
        await client.aclose()
        return first is second

    assert asyncio.run(_twice()) and asyncio.run(_twice())  # and survives a new event loop


def test_slow_hub_log_never_delays_the_lens_and_nothing_covers_an_active_turn():
    class SlowLogHub(FakeHub):
        async def post_frame_event(self, *args, **kwargs):
            await asyncio.sleep(0.5)
            return await super().post_frame_event(*args, **kwargs)

    transport = FakeTransport()
    service = FrameBridgeService(hub=SlowLogHub(), transport=transport)

    async def _go():
        service._outbox = asyncio.Queue()
        worker = asyncio.create_task(service._outbox_loop())
        start = asyncio.get_running_loop().time()
        for i in range(4):
            await service.send_display("Line", str(i))
        elapsed = asyncio.get_running_loop().time() - start
        service._turn_active = True
        await service._handle_live_event({"event": "notification_created", "data": {"title": "Noise"}})
        worker.cancel()
        return elapsed

    assert asyncio.run(_go()) < 0.3
    assert transport.texts == ["Line\n0", "Line\n1", "Line\n2", "Line\n3"]


def test_each_bridge_run_gets_its_own_daise_conversation():
    first = FrameBridgeService(hub=FakeHub(), transport=FakeTransport())
    pinned = FrameBridgeService(hub=FakeHub(), transport=FakeTransport(), session_id="frame-session-test")

    assert first.session_id.startswith("frame-") and first.session_id != "frame-session"
    assert pinned.session_id == "frame-session-test"  # an explicit id is kept


def test_tap_to_talk_says_speak_now_only_after_the_mic_is_live():
    class MicTransport(FakeTransport):
        async def collect_audio_phrase(self, *, timeout_s: float = 8.0, on_started=None) -> bytes:
            self.texts.append("<mic on>")
            if on_started is not None:
                await on_started()
            return b""

    transport = MicTransport()
    service = FrameBridgeService(hub=FakeHub(), transport=transport)
    asyncio.run(service._run_tap_to_talk())

    order = transport.texts
    assert order.index("<mic on>") < order.index("Listening\nSpeak now")


def test_frame_bridge_skips_model_warm_up_unless_enabled(monkeypatch):
    import blackfong_ecosystem.frame_bridge as fb

    loads = []
    monkeypatch.setattr(fb, "_load_whisper_model", lambda: loads.append("whisper"))
    service = FrameBridgeService(hub=FakeHub(), transport=FakeTransport())

    assert service.warm_up_models is False  # tests and one-shot CLI runs never load models

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json):
            loads.append((url.rsplit("/", 2)[-2:], json))
            return httpx.Response(200, request=httpx.Request("POST", url))

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    asyncio.run(service._warm_up())

    assert loads[0] == "whisper"
    assert loads[1][0] == ["api", "chat"] and loads[1][1]["keep_alive"].startswith("-")
    # Same load settings as a real D.A.I.S.E turn, or Ollama reloads the model on the first question.
    from blackfong_ecosystem.model_routing import backend_options_for_context

    turn = backend_options_for_context({"analysis_mode": "fast"}, "jarvis")
    primed = loads[1][1]
    assert {k: primed["options"][k] for k in ("num_ctx", "num_gpu")} == {k: turn[k] for k in ("num_ctx", "num_gpu")}
    # ...and the same opening instructions, so the model has already read them.
    from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent

    agent = JARVISAgent.__new__(JARVISAgent)
    messages, _ = agent._build_chat_messages("What time is it?", {"reply_char_budget": fb.FRAME_REPLY_CHAR_BUDGET})
    assert primed["messages"][0] == messages[0]


def test_frame_bridge_throttles_10hz_imu_stream_and_accepts_raw_compass_tuple():
    hub = FakeHub()
    service = FrameBridgeService(hub=hub, transport=FakeTransport())

    async def _stream() -> None:
        for _ in range(30):  # ~3 s of 10 Hz samples, head rolled the whole time
            await service.handle_imu({"pitch": 0, "roll": 30, "compass": (120, -40, 300)})
        await service.handle_imu({"pitch": 0, "roll": 0, "compass": (120, -40, 300)})  # gesture released

    asyncio.run(_stream())

    imu_events = [p for t, p in hub.events if t == "frame_imu_observation"]
    assert len(imu_events) == 2  # first sample + the change when the gesture ended
    assert imu_events[0]["heading"] is None
    assert len(hub.gestures) == 1  # held rotate is not re-sent 10x/s


def test_frame_bridge_run_exits_when_ble_link_drops_so_supervisor_can_reconnect():
    class DroppingTransport(FakeTransport):
        def is_connected(self) -> bool:
            return False  # glasses walked out of range / went to sleep

    hub = FakeHub()
    transport = DroppingTransport()
    service = FrameBridgeService(hub=hub, transport=transport)

    async def _run() -> None:
        service._link_watchdog = lambda: FrameBridgeService._link_watchdog(service, interval_s=0.01)  # type: ignore[method-assign]
        await asyncio.wait_for(service.run(), timeout=5)

    try:
        asyncio.run(_run())
    except ConnectionError as exc:
        assert "link lost" in str(exc)
    else:
        raise AssertionError("run() should raise when the BLE link drops")
    assert transport.connected is False
    assert hub.reports[-1][1]["status"] == "offline"


def test_operator_chat_accepts_frame_origin_modality_and_context(tmp_path: Path):
    event_store = EventStore(tmp_path / "events.db")
    event_store.init_db()
    memory = ConversationMemoryService(event_store=event_store, vector_store=NullVectorStore())

    class StubOrchestrator:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Any, Dict[str, Any]]] = []

        def process_input(self, text, modality, context=None):
            self.calls.append((text, modality, dict(context or {})))
            return {"response": "voice routed", "confidence": 0.8, "agent": "daise"}

    orchestrator = StubOrchestrator()
    service = OperatorChatService(memory_service=memory, orchestrator=orchestrator)

    result = service.send_message(
        message="frame voice command",
        modality="voice",
        context={"input_origin": "frame", "device_id": "frame"},
    )

    assert result["status"] == "complete"
    text, modality, context = orchestrator.calls[0]
    assert text == "frame voice command"
    assert getattr(modality, "value", modality) == "voice"
    assert context["input_origin"] == "frame"
    assert context["transport"] == "frame"
    assert context["device_id"] == "frame"
    assert context["analysis_mode"] == "standard"
    assert result["analysis_mode"] == "standard"


def test_operator_chat_keeps_grounded_followup_continuity_for_shared_session(tmp_path: Path):
    event_store = EventStore(tmp_path / "events.db")
    event_store.init_db()
    memory = ConversationMemoryService(event_store=event_store, vector_store=NullVectorStore())

    class RecallOrchestrator:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Dict[str, Any]]] = []

        def process_input(self, text, modality, context=None):
            context = dict(context or {})
            self.calls.append((text, context))
            session_id = str(context.get("session_id") or memory.create_session_id())
            correlation_id = str(context.get("correlation_id") or memory.create_correlation_id())
            request_id = str(context.get("request_id") or memory.create_correlation_id()[:8])
            analysis_mode = str(context.get("analysis_mode") or "standard")

            query_event = memory.persist_user_turn(
                session_id=session_id,
                correlation_id=correlation_id,
                text=text,
                modality="text",
                routed_agent="daise",
                analysis_mode=analysis_mode,
                request_id=request_id,
            )
            memory_context = memory.build_context(
                session_id=session_id,
                query=text,
                agent_name="daise",
                analysis_mode=analysis_mode,
                request_id=request_id,
                transport=str(context.get("transport") or "operator_chat"),
            )
            grounded = (
                memory_context.get("grounded_memory_answer")
                or memory_context.get("grounded_conversation_answer")
                or {}
            )
            response_text = str(grounded.get("answer") or "").strip() or f"stored:{text}"
            memory.persist_agent_response(
                session_id=session_id,
                correlation_id=correlation_id,
                agent_name="daise",
                response_text=response_text,
                confidence=0.9,
                modality="text",
                parent_event_id=query_event.id,
                provider="conversation_memory" if grounded else "heuristic",
                model="deterministic-memory-grounded" if grounded else "operator-chat-test-model",
                success=True,
                request_id=request_id,
            )
            return {
                "response": response_text,
                "confidence": 0.9,
                "agent": "daise",
                "selected_agent": "daise",
                "provider": "conversation_memory" if grounded else "heuristic",
                "model": "deterministic-memory-grounded" if grounded else "operator-chat-test-model",
                "analysis_mode": analysis_mode,
                "request_id": request_id,
                "session_id": session_id,
            }

    orchestrator = RecallOrchestrator()
    service = OperatorChatService(memory_service=memory, orchestrator=orchestrator)

    first = service.send_message(
        message="We have been working on response latency, Telegram grounding, and HUD improvements.",
        session_id="shared-followup-session",
        context={"input_origin": "hud", "transport": "hud"},
    )
    second = service.send_message(
        message="and telegram?",
        session_id="shared-followup-session",
        context={"input_origin": "hud", "transport": "hud"},
    )

    assert first["status"] == "complete"
    assert second["status"] == "complete"
    assert second["analysis_mode"] == "standard"
    assert "response latency" in second["result"]["response"] or "Telegram grounding" in second["result"]["response"]
    assert orchestrator.calls[1][1]["transport"] == "hud"
