<div align="center">

<img src="assets/brand/github-banner.svg" alt="O.B.E.O.S. — Offline-first intelligence environment. A Blackfong project." width="1200">

**Offline-first intelligence environment.**

![Stage](https://img.shields.io/badge/stage-Release%20candidate%20gated-79e0cd?style=for-the-badge&labelColor=0c1220)

[Quick start](#quick-start) · [Product identity](#current-product-truth) · [Architecture](#architecture-summary) · [Packaging](#packaging-status)

</div>

---

# O.B.E.O.S.

| Govern | Interact | Inspect |
|---|---|---|
| Blackfong spine, policy and memory | D.A.I.S.E. and native Workspace | Thoughtglass and Memory Chamber |

O.B.E.O.S. is the **Official Blackfong Environment Operating System**: a sovereign, offline-first intelligence environment built around one governing spine, one shared memory system, and multiple operator surfaces.

This repo is not just a chat UI.

It is the active product source for:

- the **Blackfong** governing spine
- the **D.A.I.S.E.** visible assistant
- the native **Blackfong Workspace** operator shell
- the **Thoughtglass** live cognition surface
- the **Memory Chamber** analysis workbench
- the Kubuntu/Plasma O.B.E.O.S. deployment and branding path

## Earth desktop

Blackfong Workspace is the default Windows operator shell. OBEOS Earth is an optional spatial surface; it is not launched automatically with Workspace. Start it explicitly with `blackfong desktop earth` or `python -m blackfong_ecosystem.cli desktop earth`.

See the [Earth V2 operator guide](docs/earth-v2-operator.md) for offline operation, optional public-source keys, transit imports and deferred private Presence setup. The [V2 acceptance record](docs/earth-v2-acceptance.md) separates tested behavior from remaining live, native and performance gates.

## Current Product Truth

These are the current rules that packaging and branding should follow.

- **Product name**: `O.B.E.O.S.`
- **Governing authority**: `Blackfong`
- **Machine identity**: `Blackcomputer`
- **Visible assistant**: `D.A.I.S.E.`
- **Canonical operator shell**: `Blackfong Workspace` (PySide6)
- **Live cognition surface**: `Thoughtglass`
- **Deep graph/archive workbench**: `Memory Chamber`
- **Thoughtglass HUD**: supported browser-based secondary cockpit for remote access, debugging, and fallback
- **TUI**: supported fallback/home surface, not the canonical product shell

## v2 Architecture Direction

O.B.E.O.S. v2 keeps the v0.9 governing spine and contracts while adding a multimodal cognitive architecture.

The core rule is:

> **Events describe what happened. Context describes what is happening. D.A.I.S.E. determines what it means and what to do.**

The v2 architecture introduces a `context_fabric` layer between the event fabric and D.A.I.S.E. so raw subsystem activity does not become conversational noise. D.A.I.S.E. becomes multimodal at the cognitive layer, while specialized systems such as 3000, EarthGlass, and BlackForge provide observations, evidence, and capabilities.

BlackForge evolves into O.B.E.O.S.'s multimodal engineering, diagnostic, automation, and reasoning specialist with capability-based model routing. It does **not** replace D.A.I.S.E. or `event_backbone`.

See [`docs/OBEOS-v2-architecture-patch.md`](docs/OBEOS-v2-architecture-patch.md) for the full architecture and implementation plan.

## Surface Hierarchy

O.B.E.O.S. now has a clear surface hierarchy:

- **Primary local operator experience**:
  - `python desktop_shell.py` (direct native Workspace launch)
  - `blackfong desktop workspace` (managed launcher for the same shell)
  - native PySide6 `Blackfong Workspace`
- **Kubuntu guest session control**:
  - `blackfong desktop start` (systemd session transition inside Kubuntu)
- **Secondary cockpit**:
  - `blackfong hud`
  - browser-based remote/debug/operator access
- **Paired companion cockpit**:
  - `blackfong legion token` / `blackfong legion status`
  - `Legion`, a local, pairing-token-gated fullscreen cockpit (installable PWA) for a second device, with an optional Sentinel/Brilliant Frame agent bridge
- **Fallback/home authority surface**:
  - `blackfong tui`
  - `blackfong home` (Kubuntu guest session return to TUI home)

Thoughtglass HUD is still important, but it is no longer the entire product.

## Quick Start

```powershell
git clone https://github.com/5K-bit/O.B.E.O.S.git
cd O.B.E.O.S
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python -m blackfong_ecosystem.cli init
python desktop_shell.py
```

Normal chat also requires the local Ollama service and the configured default
model, `gemma4-heretic:latest`. Confirm it with `ollama list`. On a machine without
it, D.A.I.S.E. uses `llama3.2:3b` instead (`ollama pull llama3.2:3b`), which holds a
conversation noticeably worse. `BLACKFONG_DAISE_MODEL` selects another model. To hear
her without adding to her memory, run `python tools/talk_to_daise.py --chat`. Python package installation does
not install the model. Workspace warms the selected model during startup; you
can send your first message immediately and it will be sent when warmup finishes.
If warmup fails, Workspace still makes one normal chat attempt. See
[`docs/DAISE-LOCAL-RECOVERY.md`](docs/DAISE-LOCAL-RECOVERY.md) for recovery and
[`docs/operator-env.md`](docs/operator-env.md) for model runtime settings.

In WSL, `tools/daise-wsl.sh` opens her chat page on the model Windows is already
running, instead of loading a second copy. Set `BLACKFONG_WINDOWS_PYTHON` to a
Windows `python.exe` first, as a `/mnt/...` path.

`verify automated` runs the full pytest suite and is a maintainer check, not a
normal startup step. Run it when validating a code change:

```powershell
python -m blackfong_ecosystem.cli verify automated
```

If you want the browser cockpit too:

```powershell
python -m blackfong_ecosystem.cli hud
```

## Release And Deploy Record

O.B.E.O.S keeps two complementary history tracks:

- repo-tracked product history in `docs/obeos-release-log.md`
- runtime deploy history on cloud hosts in `data/deploy-history.log`

Working rule:

- local edits happen here first
- meaningful commit messages describe the improvement made
- GitHub keeps the canonical source history
- cloud pulls stay fast-forward-only and append a deployment entry after rollout

When you push or pull, leave notes that answer:

- what changed
- why it changed
- what operator or runtime behavior it should improve
- which revision is now live

## Core Commands

### System and surfaces

```powershell
blackfong init
# Maintainer only: runs the full pytest suite.
blackfong verify automated
blackfong verify surfaces
blackfong verify integrations
# Maintainer release sweep; includes automated verification.
blackfong verify full

# Start the native Workspace on Windows or Kubuntu.
blackfong desktop workspace

# Kubuntu guest only: systemd session control.
blackfong desktop status
blackfong desktop start
blackfong desktop stop

blackfong hud
blackfong tui
# Kubuntu guest only: return session authority to the TUI home target.
blackfong home
```

### Spine and agents

```powershell
blackfong spine status --mode learning
blackfong agent list --mode full
blackfong agent admit vision
blackfong tiny status
blackfong vision smoke
```

### Memory and event flow

```powershell
blackfong event-log --source user --type agent_query --text "hello" --session-id demo-session --correlation-id demo-correlation --tag boot
blackfong memory-query --keyword "hello"
blackfong daise-session "Summarize the current system state."
```

### O.B.E.O.S. packaging and VM flow

```powershell
blackfong obeos manifest
blackfong obeos shell-compat
blackfong obeos materialize --output data\obeos-remaster
blackfong obeos vm-checklist
blackfong obeos vm-acceptance-snapshot
blackfong obeos activate-home
blackfong install-plan status
blackfong install-plan validate --profile amd64-pc
```

## Kubuntu Session Contract

O.B.E.O.S. v1 standardizes on:

- `Kubuntu 24.04 LTS`
- `KDE Plasma`
- Linux shell compatibility for normal Ubuntu/Kubuntu workflows

In the Kubuntu guest, session doctrine is:

- O.B.E.O.S. owns the session
- Plasma is a managed workspace, not a second authority
- `blackfong desktop start` enters managed Blackcomputer workspace mode through systemd
- `blackfong home` returns the machine to the O.B.E.O.S. home surface

Bootstrap doctrine:

- **Stage A** keeps `graphical.target` active while the workspace, HUD, and related surfaces are smoke-tested
- **Stage B** is explicit `blackfong obeos activate-home`
- degraded fallback is mandatory if TUI-home cannot start cleanly

## Integration & Stabilization

The v0.9 stabilization branch freezes these rules:

- canonical child projects are pinned submodules rather than duplicated editable copies
- OBEOS components declare `obeos.manifest.json` schema v1
- `obeos_ecosystem.toml` is the runtime authority for first-party project inventory, commands, health checks, and knowledge collections; `obeos.manifest.json` describes an individual component and is validated/discovered separately, without auto-registering projects or starting services
- cross-component health uses OBEOS Health Contract v1 with MaxPayne as aggregator
- cross-component events use OBEOS Event Contract v1
- D.A.I.S.E. is model-led; memory, retrieval, system state, and tools provide context rather than replacement intelligence
- release-facing identity uses O.B.E.O.S., Blackfong, Blackcomputer, and D.A.I.S.E.
- the Kubuntu 24.04 LTS + KDE Plasma installer path is boot-untested and is not yet shipping-ready

See `docs/obeos-integration-stabilization-phase.md` and `docs/obeos-v0.9-release-gate.md`.

## Packaging Status

This repo already contains:

- a native workspace shell
- a Thoughtglass HUD browser cockpit
- a remaster/materialize bundle path
- Linux guest branding generation
- a VM checklist and acceptance snapshot path
- an installer-plan validation service

The external installer now targets Kubuntu 24.04 LTS + KDE Plasma. It remains boot-untested; the v0.9 release candidate is also gated on the full integration matrix and fresh evidence from a clean checkout.

## Architecture Summary

### Core components

- **Blackfong**: governing spine, routing authority, policy, memory governance
- **D.A.I.S.E.**: visible operator assistant and future multimodal cognitive layer
- **Blackcomputer**: orchestrator host and knowledge vault
- **Thoughtglass**: live operational cognition surface
- **Memory Chamber**: deep graph/archive and analysis workbench
- **Mobray**: question-only interrogator
- **TinyProgrammer**: companion participant and artifact generator
- **BlackForge**: engineering, diagnostic, automation, and multimodal reasoning specialist
- **3000**: perception specialist
- **EarthGlass**: Earth/environment specialist
- **`context_fabric`**: v2 situation-building and relevance boundary between events and D.A.I.S.E.

### Storage and memory

- immutable event spine in SQLite
- local vector storage behind the existing abstraction
- unified cognition graph for Thoughtglass / Memory Chamber / D.A.I.S.E. retrieval
- shared conversation memory across workspace, HUD, and TUI
- v2 evidence references for multimodal observations and large artifacts

### Product direction

The product is moving toward:

- stronger native-shell-first operation
- manifest-driven component integration
- contract-driven health and events
- multimodal D.A.I.S.E. reasoning
- situation-aware context aggregation
- multimodal BlackForge engineering and diagnostics
- packaging-ready Kubuntu/Plasma deployment
- a reproducible OBEOS v0.9 release candidate with a v2 architecture path

## Terminal identity

`blackfong --version` prints the installed version (source version when running an uninstalled checkout). Help identifies O.B.E.O.S. as a Blackfong project. Interactive commands display a compact product banner on stderr; automatic banners are suppressed when either output stream is redirected. Use `--no-banner` to suppress it or `--banner` before a subcommand to request it explicitly. `NO_COLOR` and `TERM=dumb` disable banner colors. Command output, exit codes, and operational status labels retain their meaning.

## Licence

Apache-2.0. See [LICENSE](LICENSE). Components vendored as submodules keep their own licences.

## AI assistance

AI tools assist with implementation, debugging, tests, and documentation.

Louis Boddie owns project direction and acceptance decisions; linked tests and release evidence document what has been verified.
