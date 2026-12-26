"""Drive a real conversation through the operator chat path and print the evidence.

Exercises the shared service entry point used by the Earth panel and HUD
(OperatorChatService.send_message). This checks the chat route, not each surface's
rendering. Prints provider, model and latency per turn to distinguish genuine model
replies from deterministic templates or heuristic fallbacks.

Writes real turns to a detached acceptance session, keeping the operator's shared
conversation untouched while retaining isolated event evidence.

    python3 tools/probe_daise_conversation.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import argparse
from pathlib import Path

# A model reply can carry any character. On a legacy Windows console stdout is
# cp1252, where printing one would raise UnicodeEncodeError and lose the whole
# run after the work was already done. Degrade the character, not the result.
try:  # pragma: no cover - depends on the host console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Test this checkout's code, whichever environment runs the script.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TURNS = [
    ("hi", "greeting"),
    ("hi", "greeting repeated -- must differ from the first"),
    ("what time is it", "deterministic fact, generated sentence"),
    ("what should we work on next in obeos?", "sets up the follow-up"),
    ("why that one", "terse follow-up -- must resolve against the previous answer"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--analysis-mode",
        choices=("fast", "standard"),
        default="standard",
        help="Chat mode to exercise (default: standard). The desktop streams in either mode.",
    )
    parser.add_argument("--max-first-token", type=float, default=5.0, help="Seconds allowed before the first word.")
    parser.add_argument("--pause", type=float, default=6.0, help="Seconds between turns, as if reading the reply.")
    args = parser.parse_args()

    from blackfong_ecosystem.config import chat_settings, llamacpp_settings

    print("=" * 72)
    print("BACKEND")
    print("=" * 72)
    print(f"  daise_backend : {chat_settings.daise_backend}")
    print(f"  daise_model   : {chat_settings.daise_model}")
    if chat_settings.daise_backend == "ollama":
        base_url = chat_settings.ollama_url.rstrip("/")
        health_url = f"{base_url}/api/tags"
        expected_model = chat_settings.daise_model
    elif chat_settings.daise_backend == "llamacpp":
        base_url = llamacpp_settings.base_url.rstrip("/")
        health_url = f"{base_url}/v1/models"
        expected_model = llamacpp_settings.model_alias
    else:
        print(f"  unsupported backend: {chat_settings.daise_backend}")
        return 2
    print(f"  health URL    : {health_url}")

    reachable = False
    try:
        import httpx

        with httpx.Client(timeout=5.0, trust_env=False) as client:
            response = client.get(health_url)
            reachable = response.status_code == 200
            print(f"  health check  : HTTP {response.status_code}")
            if reachable:
                payload = response.json()
                if chat_settings.daise_backend == "ollama":
                    names = [m.get("name") or m.get("model") for m in payload.get("models", [])]
                else:
                    names = [m.get("id") for m in payload.get("data", [])]
                print(f"  served models : {names}")
                reachable = any(
                    str(name).split(":", 1)[0] == expected_model.split(":", 1)[0]
                    for name in names if name
                )
                if not reachable:
                    print(f"  configured model {expected_model!r} is not served")
    except Exception as exc:
        print(f"  /v1/models    : UNREACHABLE ({type(exc).__name__}: {exc})")

    if not reachable:
        print()
        if chat_settings.daise_backend == "ollama":
            print(f"  Ollama is not serving configured model {expected_model!r} at {base_url}.")
            print("  Start Ollama and confirm the model with `ollama list` before retrying.")
        else:
            print("  LAUNCH FILES")
            for label, value in (
                ("binary", llamacpp_settings.binary_path),
                ("model", llamacpp_settings.model_path),
                ("mmproj", llamacpp_settings.mmproj_path),
            ):
                path = Path(value) if value else None
                exists = bool(path and path.is_file())
                size = f"{path.stat().st_size / 1e9:.2f} GB" if exists else "MISSING"
                print(f"    {label:7s} {'OK ' if exists else '!! '} {size:>10}  {value or '(unset)'}")
            print(f"    is_configured(): {llamacpp_settings.is_configured()}")

            from blackfong_ecosystem.config import paths

            log_path = paths.data_root / "logs" / "llamacpp-server.log"
            print()
            print(f"  SERVER LOG  {log_path}")
            if log_path.is_file():
                tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
                for line in tail:
                    print(f"    {line}")
            else:
                print("    (no log -- llama-server has never been launched from this checkout)")

        print()
        print("  !! Not sending any turns: this live-conversation probe would be invalid and")
        print("     could write failed turns into session history. Start the configured backend/model and retry.")
        if "--force" not in sys.argv:
            return 2
    print()

    from blackfong_ecosystem.operator_chat import OperatorChatService
    from blackfong_ecosystem.operator_session import create_detached_session_id

    from blackfong_ecosystem.backend_warmup import warm_selected_model
    from blackfong_ecosystem.orchestrator_loader import load_unified_orchestrator

    # Every surface does both at startup, before the operator can type.
    started = time.perf_counter()
    load_unified_orchestrator(required=True, instance=True)
    warm = warm_selected_model()
    print(f"startup       : {time.perf_counter() - started:.1f}s (model {warm.get('status')})")
    service = OperatorChatService()
    session_id = create_detached_session_id()
    print(f"acceptance session: {session_id}")
    replies: list[str] = []
    models: list[str] = []
    errors: list[str] = []
    completed_payloads: list[dict] = []
    first_tokens: list[float] = []

    for index, (message, intent) in enumerate(TURNS, start=1):
        print("=" * 72)
        print(f"TURN {index}: {message!r}   [{intent}]")
        print("=" * 72)
        if index > 1:
            time.sleep(max(0.0, args.pause))
        started = time.perf_counter()
        first_token_ms = None
        streamed_chunks: list[str] = []

        def on_token(chunk: str) -> None:
            nonlocal first_token_ms
            if chunk and first_token_ms is None:
                first_token_ms = (time.perf_counter() - started) * 1000
            if chunk:
                streamed_chunks.append(str(chunk))

        try:
            payload = service.send_message(
                message=message,
                session_id=session_id,
                analysis_mode=args.analysis_mode,
                stream_callback=on_token,
                include_messages=False,
                include_trace=False,
                context={"input_origin": "probe", "transport": "probe"},
            )
        except Exception as exc:
            print(f"  RAISED {type(exc).__name__}: {exc}")
            return 1
        wall_ms = (time.perf_counter() - started) * 1000
        if first_token_ms is not None:
            first_tokens.append(first_token_ms)
        session_id = payload.get("session_id") or session_id
        completed_payloads.append(payload)

        result = payload.get("result") or {}
        reply = str(result.get("response") or "").strip()
        backend_metadata = result.get("backend_metadata") or {}
        response_path = result.get("response_path") or backend_metadata.get("response_path")
        replies.append(reply)
        models.append(str(result.get("model") or ""))
        if payload.get("status") == "error" or payload.get("error"):
            errors.append(str(payload.get("error") or "error"))

        print(f"  status        : {payload.get('status')}")
        if payload.get("error"):
            print(f"  error         : {payload.get('error')}")
        if payload.get("error_type"):
            print(f"  error_type    : {payload.get('error_type')}")
        print(f"  provider      : {result.get('provider')}")
        print(f"  model         : {result.get('model')}")
        print(f"  mode          : {payload.get('analysis_mode')}")
        print(f"  first token ms: {round(first_token_ms) if first_token_ms is not None else 'none'}")
        print(f"  server ms     : {round(float(result.get('execution_time_ms') or 0))}")
        print(f"  wall ms       : {round(wall_ms)}")
        print(f"  prompt tokens : {backend_metadata.get('prompt_eval_count') or backend_metadata.get('approx_prompt_tokens')}")
        print(f"  eval ms       : {round(float(backend_metadata.get('prompt_eval_ms') or 0))} / {round(float(backend_metadata.get('generation_ms') or 0))}")
        print(f"  response_path : {response_path}")
        print("  reply         :")
        for line in (reply or "(empty)").splitlines() or ["(empty)"]:
            print(f"    {line}")
        partial = "".join(streamed_chunks).strip()
        if payload.get("status") == "error" and partial:
            print("  incomplete stream:")
            for line in partial.splitlines():
                print(f"    {line}")
        print()

    print("=" * 72)
    print("VERDICT")
    print("=" * 72)
    first, second = (replies + ["", ""])[:2]
    # Model names that mean something other than the live model answered.
    NOT_THE_MODEL = ("fallback-heuristic", "heuristic", "grounded", "deterministic", "truth-v1")
    served = [str(m or "") for m in models]
    impostors = sorted({m for m in served if any(t in m.lower() for t in NOT_THE_MODEL)})

    checks = [
        (
            "every turn used the configured live model",
            not impostors and all(
                (payload.get("result") or {}).get("provider") == chat_settings.daise_backend
                and (payload.get("result") or {}).get("model") == expected_model
                and ((payload.get("result") or {}).get("response_path")
                     or ((payload.get("result") or {}).get("backend_metadata") or {}).get("response_path")) == "live_model"
                for payload in completed_payloads
            ),
        ),
        ("the two 'hi' replies differ", bool(first) and first != second),
        ("no 'Local evidence summary' label", not any("Local evidence summary" in r for r in replies)),
        ("no turn reported an error", not errors),
        (
            f"first token within {args.max_first_token:g}s on every turn",
            len(first_tokens) == len(TURNS) and max(first_tokens) <= args.max_first_token * 1000,
        ),
        (
            "no reply mentions its private notes or explains words instead of answering",
            not any(
                marker in reply.lower()
                for reply in replies
                for marker in ("private note", "function word", "end of notes", "local runtime facts", "for this turn:")
            ),
        ),
    ]
    for label, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}")

    print()
    if impostors:
        print(f"  Not a valid test: {', '.join(impostors)} answered instead of the model.")
        print("  Start llama-server and re-run; nothing below this line means anything yet.")
    elif all(ok for _, ok in checks):
        print("  The cutover holds: every reply was generated.")
    else:
        print("  A real finding -- paste this whole output back.")

    print()
    print("=" * 72)
    print("EVENT LOG (last 6 responses in this acceptance session)")
    print("=" * 72)
    db = Path("data/events.db")
    if not db.exists():
        print(f"  {db} not found -- run from the repository root")
    else:
        connection = sqlite3.connect(str(db))
        columns = {row[1] for row in connection.execute("pragma table_info(events)")}
        if "session_id" in columns:
            rows = connection.execute(
                "select payload from events where type='agent_response' and session_id=? "
                "order by timestamp desc limit 6",
                (session_id,),
            ).fetchall()
        else:
            # Older event ledgers may not have a session column; their JSON
            # payload still carries the session identifier.
            rows = connection.execute(
                "select payload from events where type='agent_response' "
                "and json_extract(payload, '$.session_id')=? "
                "order by timestamp desc limit 6",
                (session_id,),
            ).fetchall()
        for (raw,) in rows:
            d = json.loads(raw)
            print(
                f"  {str(d.get('provider')):22s} {str(d.get('model')):26s} "
                f"{round(float(d.get('execution_time_ms') or 0)):>7} ms"
            )
        print()
        print(f"  Want: the configured backend/model ({chat_settings.daise_backend} / {expected_model}).")
        print("  A failed or heuristic response means the probe proves nothing.")
        print("  local_runtime_truth => a deterministic path still answers; a real finding.")
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
