# OBEOS Release Log

This file is the repo-tracked product history for O.B.E.O.S.

Use it to record:

- major architecture changes
- operator-surface improvements
- retrieval/runtime behavior changes
- cloud rollout milestones
- notable regressions fixed

## Logging Rules

- Keep entries newest first.
- Reference the git revision when available.
- Prefer operator-facing language over raw implementation detail.
- Keep cloud runtime deployment history in `data/deploy-history.log`; do not commit runtime-only secrets or host-specific state here.

## 2026-12-05

### Unreleased — daily-use stabilization candidate

- Blackfong Workspace is the default Windows shell; Earth starts only on request. The first chat message is retained during selected-model warmup and receives one ordinary send attempt even when warmup fails.
- D.A.I.S.E. uses CPU-only Ollama inference by default on the target ThinkPad after a short same-prompt comparison favored CPU processing. This does not pass full-conversation latency or quality acceptance.
- Seven attached repositories were fast-forwarded to their confirmed GitHub `main` commits; PYBUS was already current. The exact candidate refs are recorded in `docs/obeos-setpoint-plan.md`. The EarthGlass `App.tsx` polling fix remains local-only.
- No O.B.E.O.S. release tag was created. Full D.A.I.S.E. conversation acceptance, clean Windows recovery, and Kubuntu installed-disk boot remain open.

## 2026-08-13

### Unreleased

- Tightened shared runtime telemetry so traces now distinguish `live_model`, `grounded_memory`, `grounded_knowledge`, and fallback paths.
- Added richer model-lane breadcrumbs including selected model, attempted model chain, timeout budget, and health-forced fallback state.
- Hardened degraded-backend routing so `standard` requests can stay on a safer single-model lane instead of drifting into slower fallback chains during cloud instability.
- Documented the permanent local -> GitHub -> cloud release record workflow in the main README.
