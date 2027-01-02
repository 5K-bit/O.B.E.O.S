"""What the phone app needs to know about this hub: its features, limits, quick actions and waiting decisions."""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List

from .chat_pictures import MAX_PICTURE_BYTES

logger = logging.getLogger(__name__)

API_VERSION = 1
MAX_DIFF_LINES = 400
MAX_DIFF_CHARS = 40_000
MAX_QUICK_ACTIONS = 12
DEFAULT_QUICK_ACTIONS = [
    {"title": "Where were we?", "prompt": "What were we last working on?"},
    {"title": "Plan my day", "prompt": "Help me plan my day. Start by asking me what matters most."},
    {"title": "System check", "prompt": "How is O.B.E.O.S. running right now?"},
]


def quick_actions(path: Path) -> List[Dict[str, Any]]:
    """Buttons for the phone. Each one only sends a chat message. Edit the file to change them."""
    actions: Any = DEFAULT_QUICK_ACTIONS
    if path.exists():
        try:
            actions = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            logger.warning("Quick actions file could not be read: %s", path)
            return []
    kept = []
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict):
            continue
        title, prompt = (str(action.get(key) or "").strip() for key in ("title", "prompt"))
        if title and prompt and len(title) <= 40 and len(prompt) <= 2000:
            kept.append({"title": title, "prompt": prompt, "confirm": action.get("confirm") is True})
    return kept[:MAX_QUICK_ACTIONS]


def review_cards(file_workflow: Any, file_scope: Any) -> List[Dict[str, Any]]:
    """File changes waiting for a yes or no. One that can't be shown in full can't be approved from the phone."""
    file_workflow.list_proposals()  # marks the ones that ran out
    cards = []
    for proposal in list(file_workflow.proposals.values()):
        if proposal.state != "proposed":
            continue
        diff, why_hidden = "", ""
        if not file_scope.can_read(proposal.path):
            why_hidden = "This file can't be shown on the phone. Review it on your PC."
        else:
            lines = list(difflib.unified_diff(
                proposal.original_content.splitlines(), proposal.proposed_content.splitlines(),
                "before", "after", lineterm="",
            ))
            diff = "\n".join(lines)
            if len(lines) > MAX_DIFF_LINES or len(diff) > MAX_DIFF_CHARS:
                diff, why_hidden = "", "This change is too long to review on the phone. Review it on your PC."
        cards.append({
            "type": "review_diff",
            "id": proposal.proposal_id,
            "title": f"Change {Path(proposal.path).name}?",
            "path": proposal.path,
            "summary": proposal.summary,
            "diff": diff,
            "note": why_hidden,
            "can_apply": not why_hidden,
            "expires_at": proposal.proposal_expiry_timestamp,
        })
    return cards


def capabilities(*, actions: List[Dict[str, Any]], cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "api_version": API_VERSION,
        "limits": {"picture_bytes": MAX_PICTURE_BYTES},
        "features": ["live_replies", "stop", "picture_upload", "file_versions", "review_cards", "quick_actions"],
        "quick_actions": actions,
        "cards": cards,
    }


def skip_if_known(result: Dict[str, Any], part: str, known_version: Any) -> Dict[str, Any]:
    """Label a folder or file with a version, and leave it out when the phone already has that one."""
    if not result.get("success"):
        return result
    shown = [result.get(part), result.get("size_bytes"), result.get("truncated")]
    version = hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]
    if known_version == version:
        return {"success": True, "unchanged": True, "version": version}
    return {**result, "version": version}
