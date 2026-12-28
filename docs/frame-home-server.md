# Frame home server (Brilliant Labs Frame → D.A.I.S.E)

BLACKFONG holds the Bluetooth LE link to the original Brilliant Labs Frame glasses and relays them to the
D.A.I.S.E hub. The bridge runs **natively on Windows**, because Docker on Windows cannot reach Bluetooth LE.

```
Frame glasses ──BLE──> BLACKFONG: tools\frame_server.ps1 → blackfong frame agent ──HTTP──> D.A.I.S.E hub (127.0.0.1:8088)
                                                                                              │
iPhone 12 / iPhone XS Max / Galaxy ──Tailscale──> https://blackfong.tail12c001.ts.net:8443 ──┘
```

## Using the glasses

| Gesture | What happens |
|---|---|
| 1 tap | Status card (hub health, queue) |
| 2 taps | Tap-to-talk: speak, faster-whisper transcribes on BLACKFONG, D.A.I.S.E replies on the display |
| 3 taps | Look-and-ask: photo → D.A.I.S.E describes what matters |
| Tilt / roll head | Thoughtglass zoom / rotate gestures |

D.A.I.S.E replies, notifications and cognition faults from the hub are pushed to the display as they happen.

## Running it

The scheduled task **OBEOS Frame Bridge** starts `tools\frame_server.ps1` at logon. It reconnects with
backoff (5 s up to 60 s) when the glasses sleep, go out of range, or Bluetooth is off.

It never starts the hub. If the hub is down, the bridge waits and connects when it is back.

When you tap to talk, the lens shows "Mic starting", then "Speak now" once the mic is actually recording.
Start talking at "Speak now", or the first word is lost. On connect, the bridge loads Whisper and wakes the
lens model in the background, so the first question doesn't wait about 15 s for them to load.

```powershell
Start-ScheduledTask -TaskName 'OBEOS Frame Bridge'
```

```powershell
Stop-ScheduledTask -TaskName 'OBEOS Frame Bridge'
```

```powershell
Get-Content data\logs\frame_bridge.log -Tail 30 -Wait
```

Foreground run, or pin a specific pair: `.\tools\frame_server.ps1 -FrameName "Frame 4F"`.
Install or remove the task with `-Install` or `-Uninstall` (`-Install` keeps any `-Hub` / `-FrameName` you pass).

One-off commands: `blackfong frame send-text "hello"`, `blackfong frame capture`, `blackfong frame status`.

## The hub has one starter

The scheduled task **OBEOS Hub** runs `tools\hub_server.ps1`, the only thing that starts the hub. It starts
the hub at logon on 127.0.0.1:8088 (loopback only) and again a few seconds after it ends. It replaces a hub
that stops answering for 5 minutes, or that gives no first answer within 15 minutes of starting.

The hub also refuses to start when its port is taken, so a second copy cannot run by accident. Two used to:
on 2026-12-27 a slow boot led both this bridge and the old LegionHUD task to start one, and Windows let them
share the port.

Install it once. This also disables the old `Local Services - LegionHUD` task, which is kept so that
`-Uninstall` can bring it back:

```powershell
.\tools\hub_server.ps1 -Install
```

To restart the hub, end its process. It is back in about 15 seconds, and the glasses reconnect by themselves:

```powershell
Stop-Process -Id (Get-NetTCPConnection -LocalPort 8088 -State Listen).OwningProcess
```

The hub also runs the Event API on 127.0.0.1:8000, and `-Install` sets the user variable `OBEOS_EVENT_URL` so that
3000 can find it. See [component-event-publishers.md](component-event-publishers.md).

What it has been doing is in `data\logs\hub_server.log`. The hub's own output is in `hud.out.log` and
`hud.err.log`, with the previous run kept as `*.prev.log`.

## Reaching it from your devices (Tailscale only)

- **iPhone 12 (main)** and **iPhone XS Max (research)**: open `https://blackfong.tail12c001.ts.net:8443`
  in Safari with Tailscale on → Share → Add to Home Screen.
- **Galaxy (dev)**: same URL in the browser. For a shell, use Termius or ConnectBot to SSH to `blackfong`
  (needs Windows OpenSSH Server) and run the commands above.
- The `:8443` endpoint is `tailscale serve` (tailnet-only). Remove it with `tailscale serve --https=8443 off`.

## Response time

BLACKFONG is an i7-10610U (4-core, 15 W) with Intel UHD graphics and no CUDA, so Ollama runs CPU-only.
`llama3.2:3b` generates about 5 to 10 tokens/s here and slows further when the laptop is hot or busy.
Profiled 2026-12-18 on an isolated data copy:

| Path | Warm turn | First turn after hub restart |
|---|---|---|
| Before: `modality=voice` (voice agent re-enters the orchestrator, PC-side TTS) | ~25 s | ~49 s |
| Now: transcript sent as `text`, `analysis_mode=fast`, `reply_char_budget=220` | ~12–18 s | ~20 s |

`reply_char_budget` is an opt-in context key that D.A.I.S.E's jarvis agent honours: it adds a
"fits a heads-up display" instruction and caps `num_predict` at about budget / 3. Other channels are unaffected.
A longer question ("explain how a heat pump works") went from 40.8 s to about 26 s.
Nearly all of the remaining time is the model call itself.

**Display model.** Requests that carry `reply_char_budget` use `chat_settings.display_model` first
(`BLACKFONG_DISPLAY_MODEL`, default `llama3.2:3b`), with `daise_model` as fallback. Set it to an empty string
to turn this off. The default was `llama3.2:1b` until 2026-12-25; it is no faster once the prompt is cached,
and it gets facts wrong.

**Rehearsal, 2026-12-25.** Recorded speech through the real bridge, an isolated hub and the real models, with
only Bluetooth simulated. Times run from the end of speech to the reply reaching the lens:

| Setup | Median | Worst | Answers |
|---|---|---|---|
| Live turn before these changes | 53 s (one turn) | | correct |
| New bridge, 1b | 12-13 s | 14.5 s | 3 of 8 wrong or useless |
| New bridge + cache-friendly prompts, 3b | 12.5 s | 16.3 s | 8 of 8 good |
| Same, lens notes trimmed | 9.0 s | 12.5 s | 7 of 8 good ("Hey Blackfong" confused it; fixed) |
| Same, eight unseen questions | 7.6 s | 12.5 s | 7 of 8 good |
| Final combination with 32674c7, all 16 | 8.5 s | 12.4 s | 13 of 16 good |

Answers vary between runs: 3b said a quart is 2 cups once, and its steps for resetting a breaker were wrong.
Lowering the temperature to 0.2 made no clear difference. Don't rely on it for safety or how-to steps.

These times need Pass 2's cache-friendly prompts, which are in the same release as these bridge changes.

What changed in the bridge: one reused hub connection (building one cost ~0.9 s per message and stalled
Bluetooth), hub logging in the background, recording that stops 1 s after speech ends, no notifications or
replayed taps during a turn, and a dropped leading "Hey Blackfong". The glasses app now retries audio packets
when the radio is busy; before, a radio that was busy 20% of the time lost 21% of the speech in simulation.

**Live benchmark, 2026-12-26 (project accepted as complete).** The operator's own voice, real Bluetooth and the real
lens. Main at cb65b14, `llama3.2:3b`:

| Spoken question | Recording | Reply after recording ended | On the lens |
|---|---|---|---|
| What time is it? | 8 s (cap) | 6.3 s | Correct |
| What am I looking at? | 8 s (cap) | 3.9 s | "I don't have visual access." (true) |
| What is your name? | 3.7 s | 6.9 s | Correct |

All three were transcribed correctly, and "Speak now" appeared 0.2-0.3 s after each double tap. A fourth double tap
failed because the Bluetooth link was lost, and the bridge did not find the glasses again in the next 3 minutes. The
logs don't show why.

**Accepted as is:** the 1 s end-of-speech stop did not fire on two of three recordings. Background noise is suspected
but unproven, because sound levels are not logged.

**Known gap:** triple tap ("look") sends no image to any model, only details about the photo, so its answer
is not based on what the camera saw.

## Gotchas

- **The hub is loopback-only on port 8088.** EarthGlass's Docker web container holds `127.0.0.1:8080`, and
  `tailscale serve` can't proxy to the machine's own Tailscale IP (502). So `hub_server.ps1` runs the hub on
  `127.0.0.1:8088`, and `:8443` is `tailscale serve --bg --https=8443 http://127.0.0.1:8088`. Nothing listens on
  the LAN. The desktop "Open HUD" buttons still open `127.0.0.1:8080` (EarthGlass) on this machine; that's
  tracked on the status board.
- **"Bluetooth radio is not powered on"** in the log: turn Bluetooth on (Win+A). The task picks up
  within 60 s.
- **Frame not found**: wake the glasses (tap, or take them off the charger). If another phone app (Noa)
  holds the link, close it, because the Frame accepts one BLE host at a time.
- **frame-msg ≥ 5**: `send_lua` and `send_break_signal` live on `FrameMsg.ble`, and `connect()` takes no name.
  `BrilliantFrameTransport` handles both.
