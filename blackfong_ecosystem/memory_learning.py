"""Long-term memory of what the operator said, kept in the operator's own words.

After a conversation goes quiet, the local model labels each statement: worth keeping, or not. It never
writes the memory itself. A 3B model paraphrases badly and invents details, but labels one short message
well, so what is stored is always an exact quote with its date and the turn it came from.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

import httpx

from .config import chat_settings
from .events import Event
from .http_clients import client_for
from .memory_retrieval import subject_words
from .model_routing import active_daise_model

logger = logging.getLogger(__name__)

LEARNED = "memory_learned"
RETRACTED = "memory_retracted"
CHECKPOINT = "memory_learning_checkpoint"
KINDS = ("fact", "preference", "decision", "open_work")
QUIET_SECONDS = 120.0
MAX_STATEMENTS_PER_RUN = 12
# Conversations driven by tools, not by the operator.
NOT_THE_OPERATOR = {"probe", "benchmark", "evaluation", "test"}

SECRET = re.compile(
    r"\b(?:password|passcode|passphrase|api[ _-]?key|secret|private key|token|pin(?: code| number)?|ssn|cvv"
    r"|social security|credit card)\b|\b(?:sk|ghp|gho|xox[bp])[-_][A-Za-z0-9_-]{8,}|\b\d(?:[ -]?\d){12,18}\b",
    re.IGNORECASE,
)
# Carried out when said; see DAISE._memory_command.
_MEMORY_COMMAND = re.compile(r"(?:\S+\s+){0,2}(?:remember|forget)\b", re.IGNORECASE)
# What the assistant may do or know. The model labels these "nothing" when they sit in a long, winding message.
_GRANTS = re.compile(
    r"\b(?:approved|authori[sz]ed|from now on|(?:you(?:'re| are|re)?|your) (?:also |now )?allowed|(?:you have|giv(?:e|ing) you) (?:my |full )*permission"
    r"|you(?:'re| are|re|r)? (?:the|my) (?:main |primary |lead )?(?:operator|assistant))\b",
    re.IGNORECASE,
)
SENTENCE_END = re.compile(r"(?<=[a-z0-9)\"'][.!?])\s+|\n+")

_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": [*KINDS, "nothing"]},
        "keywords": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 6},
    },
    "required": ["kind", "keywords"],
}
_INSTRUCTIONS = """Label one message the operator wrote to their assistant.
fact: something true about their life, family, pets, health, devices or projects.
preference: how they like things.
decision: something they settled or corrected.
open_work: something they still have to do.
nothing: small talk, reactions, moods, tests, or a request for the assistant to act now.
Then give keywords someone might use later to ask about it, including related words."""
_NONE = {"kind": "nothing", "keywords": ["none", "none"]}
_EXAMPLES = (
    ("My brother Leo moved to Denver",
     {"kind": "fact", "keywords": ["brother", "Leo", "family", "lives", "Denver", "city"]}),
    ("that was pretty cool", _NONE),
    ("let's go with the blue logo", {"kind": "decision", "keywords": ["logo", "color", "blue", "design"]}),
    ("open the calendar for me", _NONE),
    ("I hate long emails", {"kind": "preference", "keywords": ["email", "length", "short", "writing"]}),
    ("I have to renew my passport", {"kind": "open_work", "keywords": ["passport", "renew", "travel", "todo"]}),
)


def label_statement(text: str, client: httpx.Client) -> Dict[str, Any]:
    messages: List[Dict[str, str]] = [{"role": "system", "content": _INSTRUCTIONS}]
    for example, label in _EXAMPLES:
        messages += [{"role": "user", "content": example}, {"role": "assistant", "content": json.dumps(label)}]
    messages.append({"role": "user", "content": text})
    response = client.post(
        f"{chat_settings.ollama_url.rstrip('/')}/api/chat",
        json={
            "model": active_daise_model(),
            "messages": messages,
            "stream": False,
            "format": _SCHEMA,
            "think": False,
            "keep_alive": chat_settings.daise_keep_alive,
            # The same runtime options as chat: Ollama reloads the model when they differ.
            "options": {
                "temperature": 0,
                "num_predict": 80,
                "num_ctx": chat_settings.daise_num_ctx,
                **chat_settings.daise_load_options(),
            },
        },
    )
    response.raise_for_status()
    return json.loads(response.json()["message"]["content"])


def statements(text: str, is_question: Callable[[str], bool]) -> List[str]:
    """The sentences that could state something lasting; the rest never reach the model."""
    found = []
    for sentence in SENTENCE_END.split(str(text or "")):
        sentence = " ".join(sentence.split())
        if len(sentence.split()) < 4 or len(sentence) > 400 or not subject_words(sentence):
            continue
        if is_question(sentence) or SECRET.search(sentence) or _MEMORY_COMMAND.match(sentence):
            continue
        found.append(sentence)
    return found


def _stems(words: Sequence[str]) -> Set[str]:
    return {word[:-1] if word.endswith("s") and len(word) > 3 else word for word in words}


class LearnedMemory:
    """Stores, recalls and retracts quotes. The event log is append-only, so a retraction is its own event."""

    def __init__(self, event_store: Any) -> None:
        self.event_store = event_store

    def all(self) -> List[Dict[str, Any]]:
        """Every memory still in force, newest first."""
        retracted = {
            memory_id
            for event in self.event_store.list_events_by_type(RETRACTED, limit=2000)
            for memory_id in event.payload.get("memory_ids") or []
        }
        return [
            {**event.payload, "id": event.id, "timestamp": event.payload.get("said_at") or event.timestamp}
            for event in self.event_store.list_events_by_type(LEARNED, limit=2000)
            if event.id not in retracted
        ]

    def remember(
        self,
        quote: str,
        *,
        kind: str = "fact",
        keywords: Sequence[str] = (),
        session_id: str = "",
        source_event_id: Optional[str] = None,
        said_at: Optional[int] = None,
    ) -> bool:
        quote = " ".join(str(quote or "").split())
        if not quote or any(item["quote"].lower() == quote.lower() for item in self.all()):
            return False
        self.event_store.add_event(
            Event.new(
                source="daise",
                type=LEARNED,
                payload={
                    "quote": quote,
                    "kind": kind if kind in KINDS else "fact",
                    "keywords": [str(word) for word in keywords if str(word).strip().lower() not in {"", "none"}],
                    "said_at": said_at or int(time.time() * 1000),
                },
                confidence=0.9,
                session_id=session_id or None,
                parent_event=source_event_id,
                tags=["conversation", LEARNED],
            )
        )
        return True

    def recall(self, query: str, *, limit: int = 3) -> List[Dict[str, Any]]:
        """Memories that share the question's subject, best match first, leaving out superseded ones."""
        wanted = _stems(subject_words(query) - {"remember", "know", "recall", "said", "told"})
        memories = self.all()
        if not wanted or not memories:
            return []
        indexed = [
            (item, _stems(subject_words(item["quote"])), _stems(subject_words(" ".join(item["keywords"]))))
            for item in memories
        ]
        weight = {
            word: math.log(1 + len(indexed) / (1 + sum(word in quote | keys for _, quote, keys in indexed))) + 0.1
            for word in wanted
        }
        scored = []
        for item, quote, keys in indexed:
            matched = wanted & (quote | keys)
            # A long question that merely brushes past a memory is about something else.
            if not matched or len(matched) * 4 < len(wanted):
                continue
            score = sum(weight[word] * (1.0 if word in quote else 0.6) for word in matched)
            scored.append((score, item["timestamp"], item, quote))
        scored.sort(key=lambda entry: entry[:2], reverse=True)
        kept: List[tuple] = []
        for entry in sorted(scored, key=lambda entry: entry[1], reverse=True):
            # Two statements about the same thing: only the newer one still holds.
            if not any(self._same_subject(entry[3], newer[3]) for newer in kept):
                kept.append(entry)
        return [entry[2] for entry in scored if entry in kept][:limit]

    @staticmethod
    def _same_subject(first: Set[str], second: Set[str]) -> bool:
        return bool(first) and len(first & second) >= 0.5 * len(first | second)

    def forget(self, query: str) -> List[str]:
        """Retract the memory that best matches, with anything it superseded. Returns the quotes."""
        best = self.recall(query, limit=1)
        subject = _stems(subject_words(best[0]["quote"])) if best else set()
        doomed = [
            item for item in self.all()
            if best and (
                item["id"] == best[0]["id"] or self._same_subject(_stems(subject_words(item["quote"])), subject)
            )
        ]
        self.event_store.add_event(
            Event.new(
                source="daise",
                type=RETRACTED,
                payload={"memory_ids": [item["id"] for item in doomed], "asked": query},
                confidence=1.0,
                tags=["conversation", RETRACTED],
            )
        )
        return [item["quote"] for item in doomed]

    def was_forgotten(self, sentence: str, said_at: int) -> bool:
        """Whether the operator asked to forget this after saying it, before it had been learned."""
        words = _stems(subject_words(sentence))
        for event in self.event_store.list_events_by_type(RETRACTED, limit=200):
            asked = _stems(subject_words(event.payload.get("asked") or ""))
            if asked and event.timestamp >= said_at and asked <= words:
                return True
        return False


def _day(memory: Dict[str, Any]) -> str:
    said = datetime.fromtimestamp(float(memory["timestamp"]) / 1000)
    year = "" if said.year == datetime.now().year else f", {said.year}"
    return f"{said:%b} {said.day}{year}"


def describe(memory: Dict[str, Any]) -> str:
    return f'{_day(memory)}: "{memory["quote"]}"'


def recollection(memory: Dict[str, Any], speaker: str, *, dated: bool = True) -> str:
    # Naming her tells the model who "you" is inside the quote. With "said to you", it took "you are the main
    # operator" to mean the person it was talking to.
    verb = f"{'asked' if memory.get('kind') == 'asked' else 'told'} D.A.I.S.E."
    when = f"On {_day(memory)} " if dated else ""
    return f'{when}{speaker} {verb}: "{memory["quote"]}"'


class MemoryLearner:
    """Runs the labelling in the background once the operator has been quiet for a while."""

    enabled = True

    def __init__(
        self, memory_service: Any, *, learned: LearnedMemory, quiet_seconds: float = QUIET_SECONDS
    ) -> None:
        self.memory_service = memory_service
        self.learned = learned
        self.quiet_seconds = quiet_seconds
        self._lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None
        self._client: Optional[httpx.Client] = None
        self._generation = 0

    def pause(self) -> None:
        """A turn is starting: give the model back to the conversation at once."""
        with self._lock:
            self._generation += 1
            timer, self._timer = self._timer, None
            client, self._client = self._client, None
        if timer is not None:
            timer.cancel()
        if client is not None:
            client.close()

    def turn_finished(self, *, session_id: str, origin: str = "", started_ms: Optional[int] = None) -> None:
        if not self.enabled or chat_settings.daise_backend != "ollama":
            return
        if origin in NOT_THE_OPERATOR:
            if session_id not in self._skipped_sessions():
                self.memory_service.event_store.add_event(
                    Event.new(source="daise", type=RETRACTED, payload={"skip_session": session_id}, confidence=1.0)
                )
            return
        if self._checkpoint() is None:
            # Begin with this conversation. Older history holds test turns that were never the operator's.
            self._save_checkpoint((started_ms or int(time.time() * 1000)) - 1)
        self.pause()
        with self._lock:
            generation = self._generation
            self._timer = threading.Timer(self.quiet_seconds, self._run, args=(generation,))
            self._timer.name = "memory-learner"
            self._timer.daemon = True
            self._timer.start()

    def _run(self, generation: int) -> None:
        try:
            self.learn_pending(generation=generation)
        except Exception:
            if generation == self._generation:  # not simply interrupted by a new turn
                logger.warning("memory_learning_failed", exc_info=True)
        else:
            from .chat_backends import repeat_last_prime

            if generation == self._generation:
                # Labelling displaced the conversation from the model's cache.
                repeat_last_prime()

    def _skipped_sessions(self) -> Set[str]:
        events = self.memory_service.event_store.list_events_by_type(RETRACTED, limit=2000)
        return {str(event.payload["skip_session"]) for event in events if event.payload.get("skip_session")}

    def _checkpoint(self) -> Optional[int]:
        latest = self.memory_service.event_store.list_events_by_type(CHECKPOINT, limit=1)
        return int(latest[0].payload["through_ms"]) if latest else None

    def _save_checkpoint(self, through_ms: int) -> None:
        self.memory_service.event_store.add_event(
            Event.new(source="daise", type=CHECKPOINT, payload={"through_ms": through_ms}, confidence=1.0)
        )

    def learn_pending(self, *, generation: Optional[int] = None) -> int:
        """Label the operator's statements since the last run. Returns how many were kept."""
        through = self._checkpoint()
        if through is None:
            return 0
        turns = self.memory_service.event_store.list_events_between(
            through + 1, int(time.time() * 1000), source="user", type="agent_query", limit=200
        )
        skipped = self._skipped_sessions()
        kept = asked = 0
        done = through
        client = client_for(chat_settings.ollama_url, timeout=httpx.Timeout(connect=2.0, read=60.0, write=10.0, pool=2.0))
        with self._lock:
            if generation is not None and generation != self._generation:
                client.close()
                return 0
            self._client = client
        try:
            for turn in turns:
                session_id = str((turn.metadata or {}).get("session_id") or "")
                found = [] if session_id in skipped else statements(turn.payload.get("text") or "", self.memory_service._looks_like_question_topic)
                if asked and asked + len(found) > MAX_STATEMENTS_PER_RUN:
                    break
                for sentence in found:
                    if self.learned.was_forgotten(sentence, turn.timestamp):
                        continue
                    asked += 1
                    label = label_statement(sentence, client)
                    if label.get("kind") not in KINDS and _GRANTS.search(sentence):
                        label = {**label, "kind": "decision"}
                    if label.get("kind") in KINDS:
                        kept += self.learned.remember(
                            sentence,
                            kind=label["kind"],
                            keywords=label.get("keywords") or (),
                            session_id=session_id,
                            source_event_id=turn.id,
                            said_at=turn.timestamp,
                        )
                done = turn.timestamp
        finally:
            client.close()
            if done > through:
                self._save_checkpoint(done)
        return kept
