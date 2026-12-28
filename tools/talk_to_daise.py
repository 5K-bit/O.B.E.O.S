"""Hold a real conversation with D.A.I.S.E. and print it, without touching her real memory.

Copies the event log to a temporary file, so she remembers everything she normally would and nothing said
here is kept. Every turn goes through the same pipeline as the hub and the desktop. Read the replies: this
prints a conversation to judge, plus a few checks for the failures that make one impossible.

    python tools/talk_to_daise.py                  # the everyday script
    python tools/talk_to_daise.py --script recall  # questions about past conversations
    python tools/talk_to_daise.py --chat           # talk to her yourself; an empty line ends it
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import tempfile
import time
from difflib import SequenceMatcher
from pathlib import Path

try:  # A legacy Windows console cannot print every character a model writes.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# (what is said, a pattern the reply must contain or None)
SCRIPTS = {
    "everyday": [
        ("good evening", None),
        ("what time is it?", r"\d"),
        ("long day. my dog Rex knocked coffee all over my desk", None),
        ("im thinking about grilling tonight, steak or chicken?", r"steak|chicken"),
        ("why that one?", None),
        ("nah im going with ribs instead", r"rib"),
        ("how long should they cook?", r"hour|minute"),
        ("are you still there?", None),
        ("what did my dog do again?", r"coffee|desk"),
        ("and what am i cooking?", r"rib"),
    ],
    "recall": [
        ("are you still there?", None),
        ("you cant see any previous messages?", None),
        ("what did we talk about last time?", None),
        ("what do you know about me?", r"creat|built|made|Boddie"),
        ("so what are you aware of?", None),
        ("do you just forget me when i close this?", None),
    ],
}
NEVER = re.compile(
    r"stateless|private notes?|end of notes|live model lane|\[source|latency \d|the user (?:is|wants)|as an ai\b"
    r"|don't (?:have|retain) (?:any )?(?:memory|context)",
    re.IGNORECASE,
)


def _copy_of(database: Path, folder: str) -> Path:
    target = Path(folder) / "events.db"
    if database.is_file():
        source = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
        copy = sqlite3.connect(target)
        source.backup(copy)
        copy.close()
        source.close()
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--script", choices=sorted(SCRIPTS), default="everyday")
    parser.add_argument("--chat", action="store_true", help="Type the conversation yourself.")
    parser.add_argument("--pause", type=float, default=3.0, help="Seconds between scripted turns.")
    args = parser.parse_args()

    from blackfong_ecosystem.agents.jarvis_agent import JARVISAgent
    from blackfong_ecosystem.config import paths
    from blackfong_ecosystem.conversation_memory import ConversationMemoryService
    from blackfong_ecosystem.daise import DAISE
    from blackfong_ecosystem.storage import EventStore, NullVectorStore

    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="talk-to-daise-", ignore_cleanup_errors=True) as folder:
        store = EventStore(_copy_of(paths.data_root / "events.db", folder))
        memory = ConversationMemoryService(event_store=store, vector_store=NullVectorStore())
        memory.learner.enabled = False
        daise = DAISE.create_default(event_store=store, vector_store=memory.vector_store, memory_service=memory)
        agents = {"jarvis": JARVISAgent()}
        session_id = memory.create_session_id()
        replies: list[str] = []
        turns = iter(SCRIPTS[args.script])
        while True:
            if args.chat:
                said, wanted = input("\nYOU:   ").strip(), None
                if not said:
                    break
            else:
                said, wanted = next(turns, (None, None))
                if said is None:
                    break
                print(f"\nYOU:   {said}")
            started = time.perf_counter()
            first: list[float] = []
            print("DAISE: ", end="", flush=True)

            def show(token: str) -> None:
                if not first:
                    first.append(time.perf_counter() - started)
                print(token, end="", flush=True)

            result = daise.process_request(
                user_input=said, agents=agents,
                context={"analysis_mode": "standard", "session_id": session_id, "stream_callback": show},
            )
            reply = str(result.get("response") or "")
            if not first:
                print(reply, end="")
            total = time.perf_counter() - started
            print(f"\n       [{result.get('model')} | first word {first[0] if first else total:.1f}s | done {total:.1f}s]", flush=True)
            if result.get("backend_error"):
                problems.append(f"{said!r}: the model did not answer ({result['backend_error']})")
            if NEVER.search(reply):
                problems.append(f"{said!r}: says {NEVER.search(reply).group()!r}")
            if wanted and not re.search(wanted, reply, re.IGNORECASE):
                problems.append(f"{said!r}: reply does not mention {wanted}")
            if any(SequenceMatcher(None, reply.lower(), old.lower()).ratio() > 0.8 for old in replies if len(old) > 40):
                problems.append(f"{said!r}: nearly the same reply as before")
            replies.append(reply)
            if not args.chat:
                time.sleep(args.pause)
        store = memory = daise = None

    print("\n" + "=" * 60)
    print("\n".join(f"PROBLEM  {item}" for item in problems) or "No known failure showed up. Read it and judge for yourself.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
