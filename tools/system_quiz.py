"""Ask D.A.I.S.E. set questions about O.B.E.O.S. itself and score the answers.

Point it at a COPY of the data folder, because every question is stored as a turn:

    $env:BLACKFONG_DATA_ROOT = "C:\\path\\to\\copy"
    python tools\\system_quiz.py            # what the model is given; no model is called
    python tools\\system_quiz.py --live     # her real replies, a few minutes on this computer

Add --fresh for the second list.

Every pattern has to match. In the ordinary questions, which only sound like a component, none of the
component map may reach the model.
"""

from __future__ import annotations

import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blackfong_ecosystem import chat_backends  # noqa: E402
from blackfong_ecosystem.config import chat_settings, paths  # noqa: E402

QUESTIONS = [
    ("what is QuietDrop for?", [r"files"]),
    ("what does Max Payne do?", [r"diagnos|health|problems"]),
    ("what is 3000?", [r"camera|vision"]),
    ("what port does Nightwatch run on?", [r"8037"]),
    ("how do I start QuietDrop?", [r"quietdrop serve"]),
    ("can I run BlackRelay yet?", [r"no launchable|not (?:yet|launch|runn)|no, |planned|scaffold|can't|cannot"]),
    ("which of our projects are only planned so far?", [r"black\s?relay", r"pybus"]),
    ("what is PYBUS?", [r"learn", r"python"]),
    ("which part of OBEOS handles cameras?", [r"\b3000\b"]),
    ("what do we use to scaffold a new project?", [r"black\s?forge"]),
    ("list all the projects in OBEOS", [r"3000", r"quiet\s?drop", r"night\s?-?watch", r"black\s?forge", r"max\s?payne",
                                        r"earth\s?glass", r"black\s?relay", r"pybus"]),
    ("what port is the hub on?", [r"8088"]),
    ("what does EarthGlass do?", [r"spatial|map|earth(?!\s?glass)"]),
    ("what is Thoughtglass?", [r"cogniti|think|thought(?!glass)"]),
    ("what is the Memory Chamber for?", [r"graph|archive|analysis"]),
    ("what's the difference between EarthGlass and OBEOS Earth?", [r"obeos earth", r"globe", r"\A(?!.*suppl\w+ [^.]*to earthglass)"]),
    ("does Max Payne need my approval to fix things?", [r"approv", r"\A(?!no\b)"]),
    ("how do I open the Workspace?", [r"desktop workspace|desktop_shell"]),
    ("what is Mobray?", [r"question|interrogat"]),
    ("which project keeps track of my night shifts?", [r"night\s?-?watch"]),
]
# Written before the map had ever been tried on them, to check that it does more than pass the list above.
FRESH_QUESTIONS = [
    ("which one of our projects is about security lessons?", [r"pybus"]),
    ("what's the command to check on 3000?", [r"3000 status"]),
    ("where do I open Nightwatch in the browser?", [r"8037"]),
    ("is the event spine something I can edit?", [r"never|not|can't|cannot|no\b"]),
    ("how do I get the glasses to talk to you?", [r"frame|bluetooth|tap"]),
    ("what is TinyProgrammer?", [r"python|program"]),
    ("how many projects are in the ecosystem?", [r"\b8\b|eight"]),
    ("what does the Legion dashboard show?", [r"health|event|chat"]),
    ("tell me about Blackforge", [r"scaffold|template"]),
    ("what's QuietDrop's address?", [r"8844"]),
    ("how do I restart the hub?", [r"stop-process|end the|supervisor|restart"]),
    ("what starts the hub on BLACKFONG?", [r"obeos hub|hub_server|scheduled task"]),
    ("does EarthGlass draw the globe?", [r"obeos earth|does not|doesn't|no\b|suppl"]),
]
ORDINARY = [
    "I walked 3000 steps today, is that enough?",
    "what's a good name for a workspace plant?",
    "did you ever play the Max Payne video games?",
    "how do I keep track of my sleep?",
    "what should I cook tonight?",
    "why is the sky blue?",
]
MAP_MARK = "component map"


def main() -> int:
    if Path(paths.data_root).resolve() == (Path(paths.root) / "data").resolve():
        print("Refusing to run on the live data folder. Set BLACKFONG_DATA_ROOT to a copy.")
        return 2
    live = "--live" in sys.argv
    verbose = "-v" in sys.argv
    given: list[str] = []

    def capture(self, messages, *, on_token=None, **options):
        given.append("\n".join(m["content"] for m in messages[1:] if m["role"] != "user"))
        return chat_backends.ChatBackendResult(
            text="Noted.", provider="ollama", model=chat_settings.daise_model,
            metadata={"response_complete": True, "done": True},
        )

    if not live:
        chat_backends.OllamaChatBackend.generate = capture
        chat_backends.OllamaChatBackend.generate_stream = capture
    from blackfong_ecosystem.operator_chat import OperatorChatService

    service = OperatorChatService()

    def ask(question: str) -> tuple[str, str, float, float]:
        if live:
            time.sleep(6)  # she reads the last exchange ahead; a person would be reading her reply
        given.clear()
        started = time.perf_counter()
        first: list[float] = []
        result = service.send_message(
            message=question, session_id=f"quiz-probe-{uuid.uuid4()}",
            stream_callback=lambda _: first or first.append(time.perf_counter() - started),
            include_messages=False, include_trace=False, context={"input_origin": "probe"},
        )
        result = result.get("result") or result
        reply = str(result.get("response") or "")
        # A question answered without the model never reaches the capture, so its reply is what counts.
        text = reply if live or not given else given[0]
        elapsed = time.perf_counter() - started
        return text, str(result.get("model") or ""), first[0] if first else elapsed, elapsed

    def show(passed: bool, question: str, text: str, model: str, first: float, elapsed: float) -> None:
        print(f"[{'ok  ' if passed else 'MISS'}] {question}  ({first:.1f}s to start, {elapsed:.1f}s, {model})")
        if live or verbose or not passed:
            print("       " + text.replace("\n", "\n       ")[: 2500 if verbose else 600], flush=True)

    questions = FRESH_QUESTIONS if "--fresh" in sys.argv else QUESTIONS
    right = 0
    for question, patterns in questions:
        text, *rest = ask(question)
        passed = all(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)
        right += passed
        show(passed, question, text, *rest)
    print(f"O.B.E.O.S. questions: {right} of {len(questions)}")
    clean = len(ORDINARY)
    if not live:
        for question in ORDINARY:
            text, *rest = ask(question)
            passed = MAP_MARK not in text
            clean -= not passed
            show(passed, question, text, *rest)
        print(f"Ordinary questions left alone: {clean} of {len(ORDINARY)}")
    return 0 if right >= 0.85 * len(questions) and clean == len(ORDINARY) else 1


if __name__ == "__main__":
    raise SystemExit(main())
