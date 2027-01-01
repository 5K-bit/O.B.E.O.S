"""What the operator thought of each reply, kept as examples of how D.A.I.S.E. should talk.

Events are only ever added, so changing a rating adds a newer one and the latest counts.
"""

from __future__ import annotations

from typing import Any, Dict

from .events import Event
from .storage import EventStore

RATINGS = ("up", "down", "none")
MAX_BETTER_CHARS = 4000


def save_reply_rating(event_store: EventStore, *, reply_id: Any, rating: Any, better: Any = None) -> Dict[str, str]:
    if rating not in RATINGS:
        raise ValueError("Rating must be up, down or none.")
    better = "" if better is None else better
    if not isinstance(better, str) or len(better) > MAX_BETTER_CHARS:
        raise ValueError(f"Keep the better reply under {MAX_BETTER_CHARS} characters.")
    reply = event_store.get_event_by_id(reply_id) if isinstance(reply_id, str) else None
    if reply is None or reply.type != "agent_response":
        raise ValueError("That reply couldn't be found.")
    metadata = reply.metadata or {}
    saved = {"rating": rating, "better": better.strip() if rating == "down" else ""}
    event_store.add_event(
        Event.new(
            source="user",
            type="reply_feedback",
            payload={"reply_event_id": reply.id, **saved},
            confidence=1.0,
            session_id=metadata.get("session_id"),
            correlation_id=metadata.get("correlation_id"),
            request_id=metadata.get("request_id"),
            parent_event=reply.id,
        )
    )
    return saved


def ratings_for_session(event_store: EventStore, session_id: str) -> Dict[str, Dict[str, str]]:
    """The latest rating of each rated reply, by the reply's event id."""
    ratings: Dict[str, Dict[str, str]] = {}
    for event in event_store.list_events_for_session(session_id, types=("reply_feedback",), limit=5000):
        ratings[str(event.payload.get("reply_event_id"))] = {
            "rating": str(event.payload.get("rating")), "better": str(event.payload.get("better") or ""),
        }
    return {reply: saved for reply, saved in ratings.items() if saved["rating"] != "none"}
