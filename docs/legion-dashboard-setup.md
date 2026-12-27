# Legion O.B.E.O.S Dashboard Setup

## What This Adds

The Legion dashboard is a local-only fullscreen PWA served by the Blackcomputer HUD.

It shows:

- Blackcomputer health, diagnostics, events, notifications, and D.A.I.S.E quick chat
- Sentinel Raspberry Pi 5 health, temperature, network, disk, RAM, and sensor readiness
- gated Sentinel sensor start/stop controls

It does not stream screens or remote desktops.

## 1. Reach The Hub

The hub on BLACKFONG already runs, on `127.0.0.1:8088`, and is reached over Tailscale only. It is never opened to the
local network, so no firewall rule is needed. With Tailscale signed in on the Legion, open:

```text
https://blackfong.tail12c001.ts.net:8443/legion
```

`tools/start-legion-hub.ps1` and `tools/install-legion-autostart.ps1` are from the earlier setup. They open port 8080
to the whole local network, so do not use them on BLACKFONG.

## 2. Pair The Legion

Open `/legion` from the Legion browser and enter the pairing token shown by:

```powershell
python -m blackfong_ecosystem.cli legion token
```

After pairing, the Legion stores a local session cookie.

## 3. Add SteamOS Gaming Mode Shortcut

On the Legion in SteamOS Desktop Mode:

1. Open Steam.
2. Add a non-Steam game.
3. Choose the browser you want to use.
4. Set the launch target to the browser executable.
5. Add a fullscreen/kiosk URL argument for your Blackcomputer hub, for example:

```text
--kiosk https://blackfong.tail12c001.ts.net:8443/legion
```

If that browser does not support `--kiosk`, use its fullscreen app/window option and point it at the same URL.

## 4. Start Sentinel Agent On Raspberry Pi 5

On Sentinel, install the project requirements or at minimum `httpx` and `psutil`.

Set the token printed by `blackfong legion token`:

```bash
export BLACKFONG_SENTINEL_AGENT_TOKEN="paste-token-here"
export BLACKFONG_HUB_URL="https://blackfong.tail12c001.ts.net:8443"
```

Run:

```bash
python -m blackfong_ecosystem.cli sentinel agent --hub "$BLACKFONG_HUB_URL" --token "$BLACKFONG_SENTINEL_AGENT_TOKEN"
```

To test one report and exit:

```bash
python -m blackfong_ecosystem.cli sentinel agent --hub "$BLACKFONG_HUB_URL" --token "$BLACKFONG_SENTINEL_AGENT_TOKEN" --once
```

## 5. Optional Autostart

Templates are included but not installed automatically.

Install Blackcomputer login autostart:

```powershell
powershell -ExecutionPolicy Bypass -File ".\tools\install-legion-autostart.ps1"
```

The installer tries Task Scheduler first. If Windows denies that, it installs a current-user Startup launcher instead:

```text
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Start OBEOS Legion HUD.cmd
```

Remove Blackcomputer login autostart:

```powershell
powershell -ExecutionPolicy Bypass -File ".\tools\uninstall-legion-autostart.ps1"
```

Blackcomputer Windows Task Scheduler template:

```text
tools/legion-hub-task.xml
```

Edit the placeholder paths before importing it into Task Scheduler.

Sentinel systemd template:

```text
tools/blackfong-sentinel.service
```

Edit `WorkingDirectory`, `BLACKFONG_HUB_URL`, and `BLACKFONG_SENTINEL_AGENT_TOKEN`, then install on the Pi:

```bash
sudo cp tools/blackfong-sentinel.service /etc/systemd/system/blackfong-sentinel.service
sudo systemctl daemon-reload
sudo systemctl enable --now blackfong-sentinel.service
```

## Useful Commands

```powershell
python -m blackfong_ecosystem.cli legion status
python -m blackfong_ecosystem.cli legion paired
python -m blackfong_ecosystem.cli sentinel status
```

On the Pi:

```bash
python -m blackfong_ecosystem.cli sentinel status --local
```
