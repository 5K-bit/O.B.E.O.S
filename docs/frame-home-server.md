# Frame home server (Brilliant Labs Frame → D.A.I.S.E)

BLACKFONG holds the Bluetooth LE link to the original Brilliant Labs Frame glasses and relays them to the
D.A.I.S.E hub. The bridge runs **natively on Windows**, because Docker on Windows cannot reach Bluetooth LE.

```
Frame glasses ──BLE──> BLACKFONG: tools\frame_server.ps1 → blackfong frame agent ──HTTP──> D.A.I.S.E hub (:8080)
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
(`BLACKFONG_DISPLAY_MODEL`, default `llama3.2:1b`), with `daise_model` as fallback. Set it to an empty string
to turn this off. Only Frame sends that budget, so the HUD, Telegram and other channels keep `llama3.2:3b`.
Benchmark, 2026-12-18, warm turns with the lens budget:

| Question | llama3.2:3b | llama3.2:1b | gemma3:1b-it-qat |
|---|---|---|---|
| What time is it? | 8.1 s | 9.2 s | 11.8 s |
| Explain how a heat pump works | 20.5 s | 10.8 s | 14.9 s (empty reply) |
| Quick dinner idea with eggs | 16.6 s | 12.0 s | 15.6 s (invented source link) |
| Average | 15.1 s | **10.7 s** | 14.1 s |

## Gotchas

- **Don't use `127.0.0.1:8080` for the hub.** EarthGlass's Docker web container publishes `127.0.0.1:8080`
  and wins that address, so anything sent there gets EarthGlass 404s. `frame_server.ps1` uses this
  machine's Tailscale IP by default.
- **`tailscale serve` can't proxy to the machine's own Tailscale IP** (502), so `:8443` currently points
  at the LAN address `192.168.1.196:8080`. If DHCP changes that address, update it or move the hub to a
  dedicated loopback port.
- **"Bluetooth radio is not powered on"** in the log: turn Bluetooth on (Win+A). The task picks up
  within 60 s.
- **Frame not found**: wake the glasses (tap, or take them off the charger). If another phone app (Noa)
  holds the link, close it, because the Frame accepts one BLE host at a time.
- **frame-msg ≥ 5**: `send_lua` and `send_break_signal` live on `FrameMsg.ble`, and `connect()` takes no name.
  `BrilliantFrameTransport` handles both.
