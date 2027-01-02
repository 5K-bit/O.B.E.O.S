"""Recall from the event spine: what the operator actually said, found by subject and date.

The spine is the memory. Everything here is read from it and nothing is written, so there is no second copy
to drift. Labels, summaries and learned quotes only help to find a moment; this returns the moment itself.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Collection, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from .memory_learning import RETRACTED, SECRET, SENTENCE_END
from .memory_retrieval import CONVERSATIONAL_WORDS, subject_words

# Sessions opened by tools. They stay in the spine and are only left out when recalling.
_TOOL_SESSION = re.compile(r"(?:^|-)(?:probe|diag|smoke|check|compare|trace|addtrace|upserttrace|logcap|recall|cache)(?:-|$)")
_SCRIPTED_REPEATS = 4
_NOISE = re.compile(r"\b(?:is|sending) a (?:debug )?test\b|\]\(<|https?://|/api/|^(?:info|error|warning|debug):", re.IGNORECASE)
_FORGET_REQUEST = re.compile(r"(?:\S+\s+){0,2}forget\b", re.IGNORECASE)
_MAX_WORDS = 26
# About four seconds of reading for the local model on this CPU.
_WORD_BUDGET = 60

_PAST = re.compile(
    r"\b(?:remember|recall|remind me|did (?:i|we)|have (?:i|we)|had (?:i|we)|i(?:'ve| have)? (?:said|told|asked|mentioned|called)"
    r"|we(?:'ve| have)? (?:talked?|discussed|said|decided|agreed|spoke)|last time|(?:past|previous|earlier|old|last) (?:chats?|conversations?|sessions?|messages?))\b",
    re.IGNORECASE,
)
# Asks for the latest conversation itself, whatever it was about.
_LAST_CONVERSATION = re.compile(
    r"\b(?:last time|(?:last|previous|earlier) (?:chats?|conversations?|sessions?|messages?)|(?:leave|left) off)\b", re.IGNORECASE
)
_FUTURE = re.compile(r"\bremember (?:to|that|this)\b|\bwill you remember\b", re.IGNORECASE)
_OVERVIEW = re.compile(r"\b(?:remember|recall|know|learn(?:ed)?|talk(?:ed)? about|discuss(?:ed)?)\b", re.IGNORECASE)
_ABOUT_OPERATOR = re.compile(r"\b(?:about me|who (?:am i|i am))\b", re.IGNORECASE)
_ASKS = re.compile(r"\?|^\W*(?:who|what|when|where|which|why|how|is|are|was|were|do|does|did|can|could|tell me)\b", re.IGNORECASE)
_OPERATOR_FACT = re.compile(
    r"\b(?:i am (?:your|the|a|an) |my (?:\w+ ){1,2}(?:is|are|was) |i (?:also )?(?:created|made|work|live|have a|like|love|prefer|hate)\b|call+ me )",
    re.IGNORECASE,
)
_DEFINING = re.compile(
    _OPERATOR_FACT.pattern + r"|\b(?:you are (?:the|my|d\.a\.i\.s\.e|daise)\b|your name is |this is your |stands? for |congratulate |we decided )",
    re.IGNORECASE,
)
# A capitalized word inside a sentence: the name of a person, place or project.
_NAMED = re.compile(r"(?<=[a-z,] )[A-Z][a-z]{2,}\b")
# How a question about the past is phrased, as opposed to what it is about.
_ASKING_WORDS = frozenset(
    """remember recall remind said say saying told tell ask asked mention mentioned talk talked discuss discussed
    conversation conversations chat chats session sessions past previous earlier last first ever when while ago did does
    day week month year yesterday today bring anything everything else know learn learned thought spoke
    stand stands mean means meaning better role full middle whole exact exactly current currently
    evening afternoon aware question questions answer answers asking listen listening feel feeling feels
    message messages see cant dont doesnt didnt wont havent isnt arent couldnt wouldnt shouldnt never always""".split()
)
_KEPT_WHEN_LOOKING_BACK = frozenset({"work", "working", "morning", "night", "make"})
_MONTHS = "january february march april may june july august september october november december".split()
_MONTH = "|".join(_MONTHS)
_IN_MONTH = re.compile(rf"\b(?:in|during|since|from|of|on|last|back in|early|late|mid)\s+(?P<month>{_MONTH})\b(?:\s+(?P<year>20\d\d))?", re.IGNORECASE)
_ON_DAY = re.compile(
    rf"\b(?:(?P<month>{_MONTH})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?|(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<month2>{_MONTH}))\b"
    r"(?:,?\s+(?P<year>20\d\d))?", re.IGNORECASE,
)
_AGO = re.compile(r"\b(?P<count>\d+|a|an|one|two|three|four|five|six) (?P<unit>day|week|month)s? ago\b", re.IGNORECASE)
_COUNTS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def is_tool_session(session_id: str) -> bool:
    return bool(_TOOL_SESSION.search(str(session_id or "")))


def about_the_past(query: str) -> bool:
    """Whether the operator is asking what was said before, rather than about the world or the system now."""
    text = str(query or "")
    return bool(_PAST.search(text)) and not _FUTURE.search(text)


_WHEN = re.compile(r"\b(?:when|dates?|what (?:day|month|year|time)|how (?:long|recently)|since)\b", re.IGNORECASE)


def asks_when(query: str) -> bool:
    """Whether the day something was said matters. Given one every time, a small model recites it every time."""
    text = str(query or "")
    return about_the_past(text) or bool(_WHEN.search(text)) or date_range(text, datetime.now()) is not None


def _tokens(text: str) -> List[str]:
    """Words, with dotted initials joined (O.B.E.O.S. is one word) and sentences run together kept apart."""
    text = re.sub(r"([a-z])\1{2,}", r"\1\1", str(text or "").lower())
    joined = re.sub(r"\b(?:[a-z]\.){2,}[a-z]?\b\.?", lambda m: m.group().replace(".", "") + " ", text)
    return re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]", "", joined))


# One idea, several everyday words.
_SAME_AS = {"made": "creat", "make": "creat", "maker": "creat", "making": "creat"}


def _stem(word: str) -> str:
    if word in _SAME_AS:
        return _SAME_AS[word]
    for ending in ("ations", "ation", "ators", "ator", "ates", "ated", "ating", "ate", "ings", "ing", "ors", "or", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def _subjects(text: str, *, looking_back: bool = True) -> Set[str]:
    if not looking_back:
        return {_stem(word) for word in subject_words(text) - _ASKING_WORDS}
    dropped = CONVERSATIONAL_WORDS - _KEPT_WHEN_LOOKING_BACK
    words = {_stem(word) for word in _tokens(text) if len(word) > 2 and word not in dropped and word not in _ASKING_WORDS}
    return words | set(re.findall(r"\d+", str(text or "")))


def names_a_subject(query: str) -> bool:
    """Whether a question asks about one thing, so that finding nothing about it is an answer."""
    return bool(_subjects(query)) or date_range(query, datetime.now()) is not None


def date_range(query: str, now: datetime) -> Optional[Tuple[datetime, datetime]]:
    """The period a question names, or None. A month or day without a year means the latest one that has begun."""
    text = str(query or "").lower()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    named = _ON_DAY.search(text)
    if named:
        month = _MONTHS.index(named["month"] or named["month2"]) + 1
        try:
            start = datetime(int(named["year"] or now.year), month, int(named["day"] or named["day2"]))
            if not named["year"] and start > now:
                start = start.replace(year=start.year - 1)
        except ValueError:
            return None
        return start, start + timedelta(days=1)
    named = _IN_MONTH.search(text)
    if named:
        month = _MONTHS.index(named["month"]) + 1
        start = datetime(int(named["year"] or (now.year if month <= now.month else now.year - 1)), month, 1)
        return start, (start + timedelta(days=32)).replace(day=1)
    if "yesterday" in text:
        return today - timedelta(days=1), today
    if re.search(r"\b(?:today|this morning|tonight)\b", text):
        return today, today + timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    if "last week" in text:
        return monday - timedelta(days=7), monday
    if "this week" in text:
        return monday, monday + timedelta(days=7)
    if "last month" in text:
        first = today.replace(day=1)
        return (first - timedelta(days=1)).replace(day=1), first
    ago = _AGO.search(text)
    if ago:
        count = _COUNTS.get(ago["count"]) or int(ago["count"])
        days = count * {"day": 1, "week": 7, "month": 30}[ago["unit"]]
        slack = {"day": 0, "week": 3, "month": 15}[ago["unit"]]
        try:
            return today - timedelta(days=days + slack), today - timedelta(days=days - slack - 1)
        except OverflowError:
            return None
    return None


@dataclass(frozen=True)
class Passage:
    event_id: str
    session_id: str
    timestamp: int
    text: str
    words: FrozenSet[str]
    initials: str
    question: bool


def _passages(text: str) -> List[str]:
    """The operator's exact words in quotable pieces; many messages have no punctuation at all."""
    pieces: List[str] = []
    for sentence in SENTENCE_END.split(str(text or "")):
        words = sentence.split()
        if not words:
            continue
        if len(words) <= _MAX_WORDS:
            pieces.append(" ".join(words))
            continue
        step = _MAX_WORDS - 8
        for start in range(0, max(1, len(words) - 8), step):
            piece = " ".join(words[start : start + _MAX_WORDS])
            pieces.append(("... " if start else "") + piece + ("" if start + _MAX_WORDS >= len(words) else " ..."))
    return pieces


class SpineRecall:
    """Reads the operator's turns from the event store, keeping only a rebuildable index in memory."""

    def __init__(self, event_store: Any, *, is_question: Callable[[str], bool]) -> None:
        self.event_store = event_store
        self.is_question = is_question
        self._lock = threading.Lock()
        self._seen: Set[str] = set()
        self._through = 0
        self._passages: List[Passage] = []
        self._messages: Counter = Counter()
        self._message_of: Dict[str, str] = {}

    def refresh(self) -> List[Passage]:
        """Index turns added since the last look."""
        with self._lock:
            while True:
                # A few seconds of overlap: another process may commit a slightly older turn late.
                since = max(0, self._through - 5_000)
                turns = self.event_store.list_events_between(since, 2**53, source="user", type="agent_query", limit=2000)
                fresh = [turn for turn in turns if turn.id not in self._seen]
                for turn in fresh:
                    self._add(turn)
                if len(turns) < 2000 or not fresh:
                    return list(self._passages)

    def _add(self, turn: Any) -> None:
        self._seen.add(turn.id)
        self._through = max(self._through, int(turn.timestamp))
        text = str(turn.payload.get("text") or "")
        session_id = str((turn.metadata or {}).get("session_id") or "")
        if not text.strip() or is_tool_session(session_id) or _FORGET_REQUEST.match(text):
            return
        message = " ".join(text.lower().split())
        self._messages[message] += 1
        self._message_of[turn.id] = message
        for piece in _passages(text):
            if _NOISE.search(piece) or SECRET.search(piece):
                continue
            tokens = _tokens(piece)
            self._passages.append(
                Passage(
                    event_id=turn.id,
                    session_id=session_id,
                    timestamp=int(turn.timestamp),
                    text=piece,
                    words=frozenset(_subjects(piece)),
                    initials="".join(token[0] for token in tokens),
                    question=bool(self.is_question(piece)),
                )
            )

    def _set_aside(self) -> Tuple[Set[str], List[Tuple[int, Set[str]]]]:
        """Sessions marked as tests, and subjects the operator asked to forget with when they asked."""
        sessions: Set[str] = set()
        forgotten: List[Tuple[int, Set[str]]] = []
        for event in self.event_store.list_events_by_type(RETRACTED, limit=5000):
            if event.payload.get("skip_session"):
                sessions.add(str(event.payload["skip_session"]))
            asked = _subjects(event.payload.get("asked") or "")
            if asked:
                forgotten.append((int(event.timestamp), asked))
        return sessions, forgotten

    def mentions(self, subject: str) -> int:
        """How many of the operator's messages a request to forget this would cover."""
        asked = _subjects(subject)
        return len({p.event_id for p in self._available(()) if asked and asked <= p.words})

    def _available(self, exclude_ids: Collection[str]) -> List[Passage]:
        sessions, forgotten = self._set_aside()
        kept: List[Passage] = []
        said: Set[str] = set()
        for passage in self.refresh():
            message = self._message_of[passage.event_id]
            key = " ".join(_tokens(passage.text))
            if passage.event_id in exclude_ids or passage.session_id in sessions or key in said:
                continue
            # The same long statement sent word for word again and again is a script, not a conversation.
            if not passage.question and len(message.split()) >= 6 and self._messages[message] >= _SCRIPTED_REPEATS:
                continue
            if any(passage.timestamp <= when and asked <= passage.words for when, asked in forgotten):
                continue
            said.add(key)
            kept.append(passage)
        return kept

    def recall(
        self,
        query: str,
        *,
        exclude_ids: Collection[str] = (),
        limit: int = 3,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """The operator's own words that answer this, oldest first. Empty when nothing really does."""
        text = " ".join(str(query or "").split())
        looking_back = about_the_past(text)
        about_operator = bool(_ABOUT_OPERATOR.search(text))
        if not text or _FUTURE.search(text):
            return []
        period = date_range(text, now or datetime.now()) if looking_back else None
        wanted = _subjects(text, looking_back=looking_back)
        acronyms = {word for word in _tokens(text) if len(word) >= 4} if re.search(r"\b(?:stands?|mean)\b", text, re.IGNORECASE) else set()
        if period:
            wanted -= {_stem(month) for month in _MONTHS}
        overview = not wanted and not acronyms and bool(_OVERVIEW.search(text)) and (looking_back or about_operator)
        latest = looking_back and not wanted and not period and bool(_LAST_CONVERSATION.search(text))
        if not wanted and not acronyms and not overview and not period and not latest:
            return []
        pool = self._available(exclude_ids)
        if latest:
            return self._as_memories(self._last_conversation(pool, exclude_ids))
        asked = " ".join(_tokens(text))
        # Asking it before, whole or in part, does not answer it now.
        pool = [passage for passage in pool if f" {' '.join(_tokens(passage.text))} " not in f" {asked} "]
        if period:
            start, end = (int(moment.timestamp() * 1000) for moment in period)
            in_period = [passage for passage in pool if start <= passage.timestamp < end]
        else:
            in_period = pool
        chosen: List[Passage] = []
        if wanted or acronyms:
            with self._lock:
                current = {passage.session_id for passage in self._passages if passage.event_id in exclude_ids}
            chosen = self._matching(
                text, wanted, acronyms, in_period, pool, looking_back=looking_back, dated=bool(period), limit=limit, current=current
            )
        if not chosen and (overview or period):
            chosen = self._highlights(in_period, about_operator=about_operator, limit=limit + 1)
        spare = _WORD_BUDGET
        affordable = []
        for passage in chosen:
            spare -= len(passage.text.split())
            if spare >= 0 or not affordable:
                affordable.append(passage)
        return self._as_memories(affordable)

    def _last_conversation(self, pool: Sequence[Passage], exclude_ids: Collection[str], limit: int = 5) -> List[Passage]:
        """The last few things said before this conversation, reaching past a very short one."""
        with self._lock:
            current = {passage.session_id for passage in self._passages if passage.event_id in exclude_ids}
        others = [passage for passage in pool if passage.session_id not in current and len(passage.text.split()) >= 4]
        chosen: List[Passage] = []
        spare = _WORD_BUDGET
        for passage in sorted(others, key=lambda p: p.timestamp, reverse=True)[:limit]:
            spare -= len(passage.text.split())
            if spare < 0 and chosen:
                break
            chosen.append(passage)
        return chosen

    @staticmethod
    def _as_memories(passages: Sequence[Passage]) -> List[Dict[str, Any]]:
        return [
            {
                "id": passage.event_id,
                "quote": passage.text,
                "kind": "asked" if passage.question else "said",
                "keywords": [],
                "timestamp": passage.timestamp,
                "session_id": passage.session_id,
            }
            for passage in sorted(passages, key=lambda passage: passage.timestamp)
        ]

    @staticmethod
    def _matching(
        query: str, wanted: Set[str], acronyms: Set[str], candidates: Sequence[Passage], pool: Sequence[Passage],
        *, looking_back: bool, dated: bool, limit: int, current: Collection[str] = (),
    ) -> List[Passage]:
        spread = Counter(word for passage in pool for word in passage.words)
        weight = {word: math.log(1 + len(pool) / (1 + spread[word])) for word in wanted}
        total = sum(weight.values()) or 1.0
        possessions = {_stem(word) for pair in re.findall(r"\bmy (?:(\w+) )?(\w+)", query.lower()) for word in pair if word}
        possessions &= wanted
        names = {_stem(word.lower()) for word in _NAMED.findall(query)} & wanted
        earliest_first = bool(re.search(r"\bfirst\b", query, re.IGNORECASE))
        asks_who = bool(re.search(r"\bwho\b", query, re.IGNORECASE))
        asks = bool(_ASKS.search(query))
        wants_clock = bool(re.search(r"\b(?:hours?|what time)\b", query, re.IGNORECASE))
        scored = []
        for passage in candidates:
            matched = wanted & passage.words
            spelled_out = any(word in passage.initials and word in _tokens(passage.text) for word in acronyms)
            if not matched and not spelled_out:
                continue
            if passage.question and not looking_back:
                continue
            # A remark that shares one word with an old one is not asking about it.
            if not looking_back and not asks and len(matched) < 2 and not spelled_out:
                continue
            coverage = sum(weight[word] for word in matched) / total
            owned = {_stem(word) for pair in re.findall(r"\bmy (?:(\w+) )?(\w+)", passage.text.lower()) for word in pair if word}
            # "my dog" is answered by whatever they said about their dog, however the question is worded.
            theirs = bool(possessions & owned & matched)
            # "What temperature does Juniper need?" shares little but the name with "Juniper has to stay below 78".
            # The same goes for something said earlier in this conversation that no longer fits in the prompt.
            related = bool(names & matched & {_stem(word.lower()) for word in _NAMED.findall(passage.text)})
            related = related or (passage.session_id in current and len(matched) >= 2)
            if not spelled_out and coverage < (0.3 if looking_back or theirs or related else 0.6):
                continue
            score = coverage + 1.5 * spelled_out
            if possessions and not possessions & owned:
                score *= 0.5  # "my name" is not answered by somebody else's name
            score += 0.5 * bool(wants_clock and re.search(r"\b\d{1,2}(?::\d\d)?\s?(?:am|pm)\b", passage.text, re.IGNORECASE))
            score += 0.3 * bool(asks_who and _OPERATOR_FACT.search(passage.text))
            score *= 0.7 if passage.question else 1.0
            scored.append((score, -passage.timestamp if earliest_first else passage.timestamp, passage))
        if not scored:
            return []
        scored.sort(key=lambda entry: entry[:2], reverse=True)
        floor = 0.55 * scored[0][0]
        chosen: List[Passage] = []
        for score, _, passage in scored:
            if len(chosen) >= limit or score < floor:
                break
            # Two pieces of one message, or one thing said twice, take a place a different memory could use.
            if any(len(passage.words & other.words) >= 0.6 * max(1, len(passage.words | other.words)) for other in chosen):
                continue
            chosen.append(passage)
        return chosen

    @staticmethod
    def _highlights(candidates: Sequence[Passage], *, about_operator: bool, limit: int) -> List[Passage]:
        """The most telling statements of a period, spread over its conversations."""
        def telling(passage: Passage) -> float:
            score = min(len(passage.words), 6) / 6 - 1.0 * passage.question
            score += min(2, len((_OPERATOR_FACT if about_operator else _DEFINING).findall(passage.text)))
            return score

        chosen: List[Passage] = []
        per_session: Counter = Counter()
        for allowance in (1, 2):
            for passage in sorted(candidates, key=lambda item: (telling(item), item.timestamp), reverse=True):
                if len(chosen) >= limit:
                    return chosen
                if len(passage.words) >= 2 and passage not in chosen and per_session[passage.session_id] < allowance:
                    chosen.append(passage)
                    per_session[passage.session_id] += 1
        return chosen
