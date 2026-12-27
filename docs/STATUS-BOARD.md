# O.B.E.O.S. / D.A.I.S.E. status board

**Read this first in any new session.** It is the single place for where things stand, what's open and what
comes next. Update it at the end of each pass. **D.A.I.S.E. reads this file live**, so an edit here is all it takes for
her to know. The detailed engineering record is still
[`obeos-setpoint-plan.md`](obeos-setpoint-plan.md). This board sits on top of it.

_Last reviewed: 2026-12-26 (PR #20 and PR #21 merged; Pass 2, the glasses work and the start of Pass 3 are live)._

---

## What we're building

O.B.E.O.S. is the operating environment. **D.A.I.S.E. is its mind.** She should be one assistant with one
memory and one voice, reachable from every surface: the Workspace desktop, TUI, HUD, Earth chat, the Frame
glasses and the phones over Tailscale. She should answer directly, say truthfully what she actually checked
or did, and act through real tools. The child projects (EarthGlass, Nightwatch, Max-Payne, Blackforge,
QuietDrop, 3000, Blackrelay, PYBUS) are her senses and hands. They are not separate products to finish one
at a time.

Rule for every future change: **does it make D.A.I.S.E. more dependable, or connect a piece to her?** If
not, it goes in the parking lot.

---

## Where we are right now

| Area | State |
|---|---|
| Canonical checkout | `Documents/Projects 2026/O.B.E.O.S (official …)`, branch `main` (switched 2026-12-26) |
| Setpoint + Frame follow-up work | **Merged** 2026-12-26 (PR #20) |
| Parked for Pass 2 | Short-follow-up context experiment (skipped memories/continuity for "what do you mean by that?"). It broke 14 tests and dropped all continuity, so it was reverted. Kept as `obeos-wip-backups/pass2-experiment-short-followup-context.patch` |
| Git identity | The repo-local `Codex <codex@local>` override is removed. Commits now use `5K` |
| Hub exposure | **Live since 2026-12-25.** One hub on **127.0.0.1:8088**; Tailscale `:8443` forwards to it (200), and the LAN address refuses connections. The **LegionHUD** scheduled task owns the hub (`Documents/Codex/2026-09-07/ar/outputs/local-services/supervise.ps1`, backup `.bak-2026-12-25-lan8080`). A Legion kiosk must now use the Tailscale URL |
| PR #18 test-suite hygiene | **Merged** 2026-12-20 |
| Old October clone `C:\Users\New User\O.B.E.O.S` | Nothing on the machine uses it. Its unique edits are saved in `obeos-wip-backups/old-clone-oct-*`. Still on disk (it also hosts the `obeos-evidence` worktree) |
| Leftover worktree | Removed (it was clean, and its branch is kept) |
| Backups | `Documents/Projects 2026/obeos-wip-backups/` |
| Issue #17 BES-1 validation backlog | Open |
| **D.A.I.S.E. daily chat** | **Live since 2026-12-26** (PR #21), learning from chats included. `llama3.2:3b` on BLACKFONG. In a quiet five-question test, replies started in 0.8–7.7 s, three of five under the 5 s target. They took up to 20 s when two programs used the model at once. The small model still gets details wrong |

## Completed projects

| Project | Completed | Benchmark |
|---|---|---|
| **Frame glasses, talk to D.A.I.S.E.** (Brilliant Labs Frame, BLACKFONG as the server) | 2026-12-26, accepted by the operator after a live test | 3 of 3 spoken questions heard correctly and answered on the lens, 3.9-6.9 s after recording ended (about 53 s on 2026-12-25). "Speak now" in about 0.3 s |

Accepted as they are, not open work: recording can run to its 8 s cap instead of stopping when speech ends (2 of 3
turns), the Bluetooth link dropped once with no known cause, and "look" does not see the photo. Details:
[`frame-home-server.md`](frame-home-server.md).

## Open threads, in priority order

1. **Clear the junk out of her old memory (Pass 3).** About 100 saved "projects" are chatter such as "Time is it", and
   the index holds test entries and library files. Needs the operator's OK.
2. **Bring the hub's supervisor into this repo.** LegionHUD starts the hub from a script in a Codex output
   folder, and `frame_server.ps1` starts one only if none is running. One owner, in version control.
3. **Desktop "Open HUD" buttons** hard-code `127.0.0.1:8080`, which opens EarthGlass on BLACKFONG. Make
   them read `BLACKFONG_HUD_PORT` (Pass 4).
4. **The Frame bridge runs on system Python 3.11**, because `frame_server.ps1` calls bare `python` (the
   LegionHUD-started hub uses `.venv`). Point it at `.venv\Scripts\python.exe`.
5. **Event backbone.** EventStore → query → Thoughtglass works end to end. The SQLite queue is a
   compatibility ledger with no consumer.
6. **EarthGlass local patch** (`obeos-earth/src/App.tsx` polling fix) is still only on this machine. Get it
   upstreamed in EarthGlass.
7. **Installer.** Kubuntu 24.04 is `boot_untested`, with no ISO built yet.
8. **Version mismatch.** `pyproject` says 0.1.0 and the docs say v0.9 RC. Pick one before tagging.
9. **`CLAUDE.md` is stale.** It still names `gemma4-heretic`/llama.cpp as the live model, but the route
    is Ollama `llama3.2:3b`.

## Things that cause confusion (rest of Pass 1)

- **Old clone** `C:\Users\New User\O.B.E.O.S` (October, `feat/workspace-v0.1`). Its edits are backed up.
  Archive or delete the folder once you've decided about `obeos-evidence`. The edits include the
  "LEGACY / CLI-DIAGNOSTIC" engines audit note, which is worth harvesting.
- **Remote branches with nothing left that isn't in `main`** (safe to delete): `brand/terminal-identity`,
  `design/github-branding-2026-10-28`, `feat/frame-home-server`, `fix/obeos-test-hygiene`,
  `fix/test-suite-hygiene` (squash-merged as #18).
- **Branches that still hold their own commits** (review, then merge or drop): `feat/workspace-v0.1` (3),
  `evidence/main-plus-workspace` (7), `release-evidence-script` (5), `docs/portfolio-readme-pass` (5),
  `chore/add-agents-md` (4), `cursor/obeos-engine-setup-5ee8` (3), `design/project-branding-2026-10` (3),
  `evidence/installer-boot-test` (3), `agent/sync-blackforge-canonical` (2),
  `chore/bes-1-engineering-standard` (2), `fix/numpy-pin` (2), `backup/pre-wipe-20261023` (keep).
- Stray untracked items: `Dict[str` (a stray file from a broken shell redirect), `tmp/`, `third_party/DEsk`.

---

## The pass plan

Work in whole passes across the system, not one feature at a time. Each pass ends with tests green,
everything committed, **its PR merged** (none left open to be forgotten), and this board updated.

### Pass 1: Consolidate (no new features)
Land the WIP in commits and a PR. Merge #18. Fix the hub bind. Harvest and retire the old clone. Prune
branches and the worktree. Commit the submodule pins and protect the EarthGlass patch.
**Done when:** `git status` is clean, `main` holds everything, there's one clone, and the full suite is green.

### Pass 2: Make D.A.I.S.E. answer like a real assistant
- Measure prompt token count per turn. The measured prompt evaluation time says the system prompt, memory
  block and grounding are too heavy for a CPU 3B model. Trim to a budget (about 1.5K tokens of context per
  turn) and keep the KV cache warm with Ollama `keep_alive`.
- Make backend choice a first-class, explicit setting: local Ollama, the obeos-cloud node, or a hosted API.
  Keep local as the offline default, with honest, visible degradation either way.
- Re-run `tools/probe_daise_conversation.py`. Gate: 5/5 turns, first token under 5 s, answers on topic.
**Done when:** you'd actually choose to talk to her every day.

**Pass 2 results (2026-12-25)**
- Slow because each turn re-read the whole conversation, unrelated index matches (comics, Python library files)
  went into every prompt, and `localhost` cost 2 s per request. All three are fixed.
- Tests wrote into the real event log and index from August to 2026-12-20. "Call me Five" was test data. Tests
  now use a throwaway data root (`BLACKFONG_DATA_ROOT`) and cannot open a real desktop.
- The glasses edits from the live checkout are combined into this branch. The live checkout now runs the merged version;
  a copy of the originals is in `obeos-wip-backups/glasses-edits-2026-12-26.patch`.

**Added 2026-12-26**
- `project_docs.py` reads this board, the README and `docs/*.md` when a question needs them. Next-step questions use
  the open threads above, and nothing has to be fed or re-indexed.
- When nothing is recorded, she is told to give her own reasoned view and never to invent project facts.
- Questions are no longer saved as "projects", unrelated saved work stays out of ordinary questions, and "why that one"
  gets the board's recorded reason (she had invented a security vulnerability).
- Measured on a copy of the real data, all turns answered by the live model: greetings, time and opinions start in
  2-5 s. Answers that read the board or a document start in 5-11 s, **over the 5 s target**.
- Still wrong at times with `llama3.2:3b`: in one of the last two runs it cut the end off the hub restart command, and
  once it claimed to have checked something it had not. Copy commands from the document, not from her.

**Still open in Pass 2**
- Clean the test entries and library files out of the live index (needs the operator's OK). Events are immutable, so
  test turns there can only be ignored, not deleted.
- One pytest group crashes at interpreter exit (0xc0000409) after every test passes. It predates Pass 2.

### Pass 3: She knows, and she learns
The model itself never changes from being used. What grows is her memory, so that is what has to work.
1. **Learn from conversation. Built 2026-12-26** (`memory_learning.py`). Two minutes after a chat goes quiet, the local
   model labels each new statement as worth keeping or not. She keeps the operator's exact words with the date, and a
   newer statement replaces an older one on the same subject. Questions are skipped, and so is anything that looks like
   a password or card number. "Remember that ...", "forget about ..." and "what do you know about me" work now.
   Learning starts with the first chat after it goes live, not with old history. The four old text patterns still run
   and should be retired with step 2. Recall matches words and keywords, so an unusual phrasing can miss.
2. **Clean what is there.** Retire the chatter saved as "work", the test entries and the library files in the index
   (needs the operator's OK; back up first).
3. **Remember past conversations.** "What did we decide about the hub last week?" finds it by topic and date, from
   any surface.
4. **Know the system.** One map of every component from `obeos_ecosystem.toml`, plus the chosen project folders,
   read-only and refreshed when files change. Keys, tokens and personal folders stay out unless added by name.
5. **Show and correct it.** A page that lists what she remembers, with delete and edit. (Chat commands work already.)
6. **Choose her brain.** Compare `llama3.2:3b` with a larger local model on the same questions, and make the model an
   explicit setting. A hosted model is a separate decision, because conversations would leave this computer.
**Done when:** you tell her something once, and days later, from a new conversation, she uses it correctly without
being reminded; and 20 set questions about O.B.E.O.S. get at least 17 right answers.

### Pass 4: One D.A.I.S.E. on every surface
Every surface goes through the one `operator_chat` path, with shared session and memory: Workspace, TUI,
HUD, Earth chat, Frame (tap-to-talk, look-and-ask) and phones over Tailscale. One conversation continues
across devices.
**Done when:** a question started on the glasses can be followed up on the phone and the desktop.

### Pass 5: Give her hands and senses
Wire child components in as tools and events: Nightwatch/Max-Payne health, EarthGlass weather, Blackforge
and QuietDrop commands. One discovery authority (`obeos_ecosystem.toml`). D.A.I.S.E. may only claim what a
tool result proves (this is already the identity rule).

### Pass 6: Cut the setpoint
Clean-clone install on Windows, Kubuntu ISO boot, fresh release evidence from exact SHAs, then tag. Daily-use
baseline frozen; new features branch from there.

---

## Parking lot (other projects, not OBEOS-critical)

| Project | State | Note |
|---|---|---|
| EarthGlass (`Documents/Earthglass`) | Active today. PR #50 open (drop soak item) | Broadcast pilot track. Untracked replay logs |
| tradebot | 10 dirty files since Oct 4 | Standalone |
| The-Assistant | 17 dirty files since Aug | Predecessor of D.A.I.S.E.? Harvest or archive |
| JARVIS-MARK-5 | 10 dirty files since Jun | Same question as The-Assistant |
| Copycat | `readiness-repro` branch, 4 dirty files | Standalone |
| Sentinel, websites, Nightwatch-OS-Netlify, DESK | No git locally | Check they're backed up on GitHub |
| `Documents/OBEOS` | Empty "Cline Kanban" repo (Dec 6) | Probably delete |
