# O.B.E.O.S. / D.A.I.S.E. status board

**Read this first in any new session.** It is the single place for where things stand, what's open and what
comes next. Update it at the end of each pass. **D.A.I.S.E. reads this file live**, so an edit here is all it takes for
her to know. The detailed engineering record is still
[`obeos-setpoint-plan.md`](obeos-setpoint-plan.md). This board sits on top of it.

_Last reviewed: 2026-12-26 (Pass 2, the glasses work, learning and recall are live; the system map is built, in review)._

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
| Hub exposure | **Live since 2026-12-25.** One hub on **127.0.0.1:8088**; Tailscale `:8443` forwards to it (200), and the LAN address refuses connections. The **OBEOS Hub** scheduled task (`tools/hub_server.ps1`) is its only starter since 2026-12-27. The old **LegionHUD** task is disabled and kept as a fallback; `hub_server.ps1 -Uninstall` brings it back. A Legion kiosk must now use the Tailscale URL |
| PR #18 test-suite hygiene | **Merged** 2026-12-20 |
| Old October clone `C:\Users\New User\O.B.E.O.S` | Nothing on the machine uses it. Its unique edits are saved in `obeos-wip-backups/old-clone-oct-*`. Still on disk (it also hosts the `obeos-evidence` worktree) |
| Leftover worktree | Removed (it was clean, and its branch is kept) |
| Backups | `Documents/Projects 2026/obeos-wip-backups/` |
| Issue #17 BES-1 validation backlog | Open |
| **D.A.I.S.E. daily chat** | **Live since 2026-12-26** (PR #21), learning from chats included. `gemma4-heretic` on BLACKFONG since 2026-12-28. The figures that follow are for the earlier `llama3.2:3b`. In a quiet five-question test, replies started in 0.8–7.7 s, three of five under the 5 s target. They took up to 20 s when two programs used the model at once. The small model still gets details wrong |

## Completed projects

| Project | Completed | Benchmark |
|---|---|---|
| **Frame glasses, talk to D.A.I.S.E.** (Brilliant Labs Frame, BLACKFONG as the server) | 2026-12-26, accepted by the operator after a live test | 3 of 3 spoken questions heard correctly and answered on the lens, 3.9-6.9 s after recording ended (about 53 s on 2026-12-25). "Speak now" in about 0.3 s |
| **Bumble, the desktop bee** (a cartoon bee that flies around the Windows desktop and lists files that could be deleted; standalone in `C:\Users\New User\bumble`, started with `bee`, not connected to O.B.E.O.S. or D.A.I.S.E.) | 2026-12-29, marked complete by the operator, who approved the bee's look and movement live | 50 of 50 tests pass. Two made-up files recycled and restored from the Recycle Bin. First real scan: 440 files in 1 s, 6 findings (182 MB). About 1.4% of the PC's CPU while flying. Not tried for real: starting at Windows sign-in, a real full-screen app, online-only cloud files |

For the glasses, accepted as they are, not open work: recording can run to its 8 s cap instead of stopping when speech ends (2 of 3
turns), the Bluetooth link dropped once with no known cause, and "look" does not see the photo. Details:
[`frame-home-server.md`](frame-home-server.md).

## Open threads, in priority order

1. **Speed of her answers.** Questions that need memory or the system map now start in about 3-6 s, down from 7-11 s
   (2026-12-27), and her model stays loaded, so a quiet spell no longer costs 20 s. Still over the 5 s target: long
   memories (6-7 s), a question asked the moment she finishes the last one (6-8 s), and long nonstop use, when the
   processor slows down, probably from heat (up to 11 s). Next: compare models (step 6).
2. **Desktop "Open HUD" buttons** hard-code `127.0.0.1:8080`, which opens EarthGlass on BLACKFONG. Make
   them read `BLACKFONG_HUD_PORT` (Pass 4).
3. **The Frame bridge runs on system Python 3.11**, because `frame_server.ps1` calls bare `python` (the
   hub uses `.venv`). Point it at `.venv\Scripts\python.exe`.
4. **Event backbone.** EventStore → query → Thoughtglass works end to end. The SQLite queue is a
   compatibility ledger with no consumer.
5. **EarthGlass local patch** (`obeos-earth/src/App.tsx` polling fix) is still only on this machine. Get it
   upstreamed in EarthGlass.
6. **Installer.** Kubuntu 24.04 is `boot_untested`, with no ISO built yet.
7. **Version mismatch.** `pyproject` says 0.1.0 and the docs say v0.9 RC. Pick one before tagging.
8. **The EarthGlass command is not installed on BLACKFONG.** The map lists `earthglass serve`, but `.venv` has no
    `earthglass` program. The other five built projects have theirs.
9. **`tools/start-legion-hub.ps1` and `install-legion-autostart.ps1` still open port 8080 to the whole network.** The guide
    now says not to use them on BLACKFONG. Make them loopback-only or remove them.
10. **`CLAUDE.md` is stale.** It still names `gemma4-heretic`/llama.cpp as the live model, but the route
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
- Tests wrote into the real event log and index from August to 2026-12-20. Tests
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
- One pytest group crashes at interpreter exit (0xc0000409) after every test passes. It predates Pass 2.

### Pass 3: She knows, and she learns
The model itself never changes from being used. What grows is her memory, so that is what has to work.
1. **Learn from conversation. Built 2026-12-26** (`memory_learning.py`). Two minutes after a chat goes quiet, the local
   model labels each new statement as worth keeping or not. She keeps the operator's exact words with the date, and a
   newer statement replaces an older one on the same subject. Questions are skipped, and so is anything that looks like
   a password or card number. "Remember that ...", "forget about ..." and "what do you know about me" work now.
   Older history is covered by step 2. Recall matches words and keywords, so an unusual phrasing can miss.
2. **Remember past conversations. Built 2026-12-26** (`spine_recall.py`). The event spine is her memory; labels, summaries
   and learned quotes only point back to it. When a question needs it, chat searches everything the operator has said, by
   subject and date, and gives her the exact words with the day they were said. When nothing is found she says so.
   - No history was changed or removed. Test sessions are ignored when recalling and stay stored. "Forget ..." now covers
     past conversations too: she stops bringing it up, and the original stays in the log.
   - Saved "work" labels count only if the message they came from really is about work. Session summaries, which had
     stopped on 2026-08-13, are written again.
   - Checked with `tools/recall_check.py` on a copy of the real history, looking at what the model is given: 51 of 53
     questions about the past, 4 of 4 things never said, and no old quotes in 29 ordinary questions. Before: 5 of 53.
   - Limits: it matches words, so a question that shares none with the original can miss. A recalled answer takes a few
     seconds longer to start, and the small model can still embroider around a correct quote.
3. **Tidy the search index.** Library files and test entries there get in the way of document search. This is the index
   only, never the conversations (needs the operator's OK; back up first).
4. **Know the system. Built 2026-12-26** (`component_map.py`). `obeos_ecosystem.toml` now lists the 8 projects and the 13
   built-in parts, and she reads it live. When a question names a part, describes one or asks for the whole list, she gets
   just the lines that answer it, plus a passage from that project's own README or `docs/` for finer points. No other file
   in the project folders is opened. To teach her about a part, edit its entry in plain, everyday words.
   - Checked with `tools/system_quiz.py` on a copy of the real data: she was given the right facts for 4 of 20 set
     questions before and 20 of 20 after. Her real replies scored 19 of 20 (goal 17). On 12 fresh questions, read by hand,
     10 were right; the two wrong ones were then fixed and rechecked.
   - It records what each part is, not whether it is running now, and she is told so. Live health is Pass 5.
   - Limits: the small model can still garble a detail it was given correctly.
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
