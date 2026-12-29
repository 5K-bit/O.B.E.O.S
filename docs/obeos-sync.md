# obeos-sync: keep Windows and Linux on the same version

| Command | Updates |
|---|---|
| `obeos-sync` | the system you are on |
| `obeos-sync --windows` | Windows |
| `obeos-sync --linux` | Linux |
| `obeos-sync --windows --linux` | both |

All of them work from both sides when Linux runs in WSL on the same computer. A separate computer or virtual machine updates itself with `obeos-sync`.

"Up to date" means the newest version of `main` on GitHub. Each system fetches it itself. Work that is not merged yet is not synced, and neither is data: each system keeps its own event log, conversations and settings.

## Install it once

**Windows**, in the OBEOS folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\install-sync-command.ps1
```

Open a new PowerShell afterwards.

**Linux** gets the command with the OBEOS install. An install from before `obeos-sync` needs one more update the old way, from the OBEOS folder on Windows:

```powershell
.\.venv\Scripts\python.exe -m blackfong_ecosystem.cli obeos materialize --output "C:\Users\Public\obeos-bundle" | Out-Null
```
```powershell
wsl -d Ubuntu-24.04 -u root -- bash /mnt/c/Users/Public/obeos-bundle/opt/obeos/bin/bootstrap-kubuntu-guest.sh headless
```

Leave out `headless` for an install with the desktop. `obeos-sync` keeps whichever kind it finds.

## What it does

**Windows**: moves `main` forward, then updates the installed parts (3000, QuietDrop, Nightwatch, BlackForge, MaxPayne) to the versions `main` asks for, and restarts the hub when something changed. The other submodules, EarthGlass included, are not touched.

It never overwrites your work. It stops when you are on another branch or have your own commits on `main`. A part with unsaved changes, or with commits that are not on GitHub, is left as it is and reported.

**Linux**: keeps its own copy of the source in `/opt/obeos/source` and installs from there. It asks for your password, because it installs system files. When an install fails, run `obeos-sync` again.

If OBEOS is in more than one WSL Linux, add `--distro NAME`.
