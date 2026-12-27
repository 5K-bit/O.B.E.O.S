"""Check what D.A.I.S.E. is actually given when asked about past conversations. No model is called.

Point it at a COPY of the data folder, because every question is stored as a turn:

    $env:BLACKFONG_DATA_ROOT = "C:\\path\\to\\copy"
    python tools\\recall_check.py C:\\path\\to\\questions.json

The questions file is a list of {"ask": "...", "expect": "regex", "group": "..."}. Use "absent" instead of
"expect" for ordinary questions where no old quote belongs. It holds private history: keep it out of git.
"""

from __future__ import annotations

import json
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blackfong_ecosystem import chat_backends  # noqa: E402
from blackfong_ecosystem.config import chat_settings, paths  # noqa: E402

QUOTES = "What you remember "


def main() -> int:
    if Path(paths.data_root).resolve() == (Path(paths.root) / "data").resolve():
        print("Refusing to run on the live data folder. Set BLACKFONG_DATA_ROOT to a copy.")
        return 2
    questions = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    verbose = "-v" in sys.argv
    given: list[str] = []

    def capture(self, messages, *, on_token=None, **options):
        given.append("\n".join(m["content"] for m in messages[1:] if m["role"] != "user"))
        return chat_backends.ChatBackendResult(
            text="Noted.", provider="ollama", model=chat_settings.daise_model,
            metadata={"response_complete": True, "done": True},
        )

    chat_backends.OllamaChatBackend.generate = capture
    chat_backends.OllamaChatBackend.generate_stream = capture
    from blackfong_ecosystem.operator_chat import OperatorChatService

    service = OperatorChatService()
    totals: dict[str, list[int]] = {}
    for item in questions:
        given.clear()
        started = time.perf_counter()
        service.send_message(
            message=item["ask"], session_id=f"recall-probe-{uuid.uuid4()}", stream_callback=lambda _: None,
            include_messages=False, include_trace=False, context={"input_origin": "probe"},
        )
        elapsed = time.perf_counter() - started
        text = given[0] if given else ""
        if "absent" in item:
            passed = bool(given) and QUOTES not in text
        else:
            passed = bool(re.search(item["expect"], text, re.IGNORECASE))
        score = totals.setdefault(item.get("group", "recall"), [0, 0])
        score[0] += passed
        score[1] += 1
        print(f"[{'ok  ' if passed else 'MISS'}] {item['ask']}  ({elapsed:.1f}s, {len(text)} characters)")
        if verbose or not passed:
            print("       " + text.replace("\n", "\n       ")[: 2500 if verbose else 700])
    for group, (passed, total) in totals.items():
        print(f"{group}: {passed} of {total}")
    return 0 if all(passed == total for passed, total in totals.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
