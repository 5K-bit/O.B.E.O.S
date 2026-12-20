# D.A.I.S.E. live conversation acceptance

Automated tests can verify routing and failure handling, but they cannot judge whether a real local model converses well on the target computer. This procedure exercises the shared operator chat path used by Workspace, Earth, and HUD.

## Current configured path

The default D.A.I.S.E. route is Ollama with `llama3.2:3b` at `http://localhost:11434`. The dedicated llama.cpp configuration is dormant unless `BLACKFONG_DAISE_BACKEND=llamacpp` is selected. Do not start or evaluate a different model by assuming it is the configured route; inspect `BLACKFONG_DAISE_BACKEND`, `BLACKFONG_DAISE_MODEL`, and `BLACKFONG_OLLAMA_URL` first.

## Before the conversation

From the repository root in PowerShell:

```powershell
& .\.venv\Scripts\python.exe -m tools.probe_daise_conversation
```

The probe checks the configured backend and confirms the configured model is served before it sends any turns. A failing preflight means the conversation result would not represent the selected model. Start or repair the configured local service, then retry. Do not use `--force` for acceptance.

The probe streams five turns through a fresh detached acceptance session, keeping them out of the active shared transcript while retaining event evidence. It records first-token, prompt-evaluation, generation, and completion latency. It checks repeated greetings, a system fact, a grounded OBEOS question, and a short follow-up. Use `--analysis-mode fast` to evaluate that mode; Standard is the default. Use the normal Workspace chat for the operator quality sign-off after the probe passes.

The probe requires every turn to report the configured provider, exact model, and `live_model` response path. A fallback or incomplete response is an acceptance failure even when the shared service remains available.

## Pass criteria

- All turns complete through the configured provider and model; no heuristic, deterministic substitute, or backend error is counted as a model reply.
- The repeated greeting receives a natural answer and does not repeat a fixed canned response.
- The time answer is accurate and expressed naturally.
- The OBEOS question is useful and the short follow-up refers to the prior answer.
- Corrections are accepted, uncertainty is stated when appropriate, and system facts are not invented.
- The transcript remains coherent across turns and appears automatically when Workspace resumes the shared session.
- The operator judges the answers usable for ordinary conversation.

Record model/provider, first-token and completion latency, failures, machine conditions, and the operator's quality decision in the current acceptance evidence. A successful probe is diagnostic evidence; it is not by itself the user's quality sign-off or cross-surface acceptance.

## Additional acceptance

Repeat the same conversation through Workspace, Earth chat, and HUD where enabled. Confirm all surfaces use the configured shared route, render failures honestly, and preserve follow-up continuity. Run this on the target ThinkPad with no competing model benchmark. The repository's synthetic tests do not replace this live hardware check.
