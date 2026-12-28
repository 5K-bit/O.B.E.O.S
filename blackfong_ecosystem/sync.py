"""obeos-sync: bring OBEOS on this computer to the newest version on main.

    obeos-sync             the system you are on
    obeos-sync --linux     the Linux install (from Windows, the one in WSL)
    obeos-sync --windows   the Windows install (from Linux, only inside WSL)

Each system updates itself from GitHub. For the other one, this asks that system to run its own obeos-sync.
The Linux install runs a copy of this file with the system's Python, so it uses the standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional
from urllib.request import ProxyHandler, build_opener

THIS_SYSTEM = "windows" if os.name == "nt" else "linux"
REPOSITORY_URL = "https://github.com/5K-bit/O.B.E.O.S.git"
BRANCH = "main"
# The parts that are installed next to OBEOS. The others are not touched.
COMPONENTS = ("3000-main", "QuietDrop", "Night-watch-OS", "Blackforge", "Max-Payne")

LINUX_COMMAND = "/usr/local/bin/obeos-sync"
LINUX_SOURCE = Path("/opt/obeos/source")
LINUX_STATE = Path("/etc/obeos")
WINDOWS_CMD = Path("/mnt/c/Windows/System32/cmd.exe")


class SyncError(RuntimeError):
    """Something the operator has to settle. Shown without a traceback."""


def run(*command: object, cwd: Optional[Path] = None) -> None:
    """Run it with its output on the screen."""
    parts = [str(part) for part in command]
    try:
        code = subprocess.run(parts, cwd=cwd).returncode
    except OSError as exc:
        raise SyncError(f"could not run {parts[0]}: {exc}") from exc
    if code != 0:
        raise SyncError(f"this step failed (code {code}): {' '.join(parts[:4])}")


def git(folder: Path, *arguments: str) -> str:
    try:
        done = subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SyncError(f"could not run git: {exc}") from exc
    if done.returncode != 0:
        raise SyncError(f"git {arguments[0]} failed in {folder}:\n{done.stderr.strip()}")
    return done.stdout.strip()


# --- Windows -----------------------------------------------------------------------------------------------


def pull_main(checkout: Path) -> str:
    """Move the checkout forward to the newest main, and return the commit it was on."""
    branch = git(checkout, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != BRANCH:
        raise SyncError(f"{checkout} is on '{branch}', not '{BRANCH}'. Nothing was changed. Switch with: git checkout {BRANCH}")
    before = git(checkout, "rev-parse", "HEAD")
    git(checkout, "fetch", "--no-recurse-submodules", "origin", BRANCH)
    # Never a merge or a reset: git refuses when your own commits or unsaved changes are in the way.
    git(checkout, "merge", "--ff-only", "FETCH_HEAD")
    return before


def update_component(checkout: Path, name: str) -> Optional[bool]:
    """True when it moved, False when it was right already, None when it was left because of your own work."""
    pinned = git(checkout, "ls-tree", "HEAD", name).split()
    if len(pinned) < 3 or pinned[1] != "commit":
        return False
    folder = checkout / name
    if (folder / ".git").exists():
        current = git(folder, "rev-parse", "HEAD")
        if current == pinned[2]:
            return False
        published = git(folder, "branch", "-r", "--contains", current) or git(folder, "tag", "--contains", current)
        if git(folder, "status", "--porcelain") or not published:
            return None
    git(checkout, "submodule", "update", "--init", "--", name)
    return True


def install_package(folder: Path) -> None:
    run(sys.executable, "-m", "pip", "install", "--quiet", "-e", folder)


def restart_hub() -> None:
    """End the hub. The OBEOS Hub task starts it again with the new code."""
    script = (
        "$ErrorActionPreference = 'SilentlyContinue'; "
        "if (-not (Get-ScheduledTask -TaskName 'OBEOS Hub')) { exit 3 }; "
        "$hub = Get-NetTCPConnection -LocalPort 8088 -State Listen | Select-Object -First 1; "
        "if ($hub) { Stop-Process -Id $hub.OwningProcess -Force }; "
        "Start-ScheduledTask -TaskName 'OBEOS Hub'; exit 0"
    )
    code = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script]).returncode
    if code == 3:
        print("There is no OBEOS Hub task on this computer, so restart the hub yourself if it is running.")
        return
    print("Restarting the hub. Phones and glasses disconnect for a moment.")
    time.sleep(5)  # the old one can still answer while it ends
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            with build_opener(ProxyHandler({})).open("http://127.0.0.1:8088/api/metrics", timeout=5):
                return
        except OSError:
            time.sleep(3)
    raise SyncError("the hub did not answer within 3 minutes. See data\\logs\\hub_server.log and hud.err.log")


def finish_windows(checkout: Path, before: str) -> List[str]:
    """The rest of the Windows update, run with the new code. Returns what still needs the operator."""
    problems: List[str] = []
    changed = git(checkout, "diff", "--name-only", before, "HEAD").splitlines()
    moved = False
    for name in COMPONENTS:
        result = update_component(checkout, name)
        if result is None:
            problems.append(f"{name} was left as it is, because it has work of yours that is not on GitHub.")
        elif result:
            print(f"Updated {name}.")
            install_package(checkout / name)
            moved = True
    if "pyproject.toml" in changed:
        install_package(checkout)
    if changed or moved:
        restart_hub()
    return problems


def sync_windows() -> List[str]:
    checkout = Path(__file__).resolve().parents[1]
    before = pull_main(checkout)
    # A new process, because the pull may have changed this file. -I: other OBEOS files must not stand in for Python's.
    code = subprocess.run([sys.executable, "-I", str(checkout / "blackfong_ecosystem" / "sync.py"), "--finish-windows", before]).returncode
    return [] if code == 0 else ["the Windows update is not complete, see above."]


# --- Linux -------------------------------------------------------------------------------------------------


def sync_linux() -> List[str]:
    if os.geteuid() != 0:
        run("sudo", LINUX_COMMAND, "--linux")
        return []
    if not (LINUX_SOURCE / ".git").exists():
        run("git", "clone", "--branch", BRANCH, REPOSITORY_URL, LINUX_SOURCE)
    git(LINUX_SOURCE, "fetch", "--no-recurse-submodules", "origin", BRANCH)
    # Only this command uses the folder, so it always follows main exactly.
    git(LINUX_SOURCE, "checkout", "--quiet", "--force", "--detach", "FETCH_HEAD")
    git(LINUX_SOURCE, "submodule", "update", "--init", "--force", "--", "3000-main")
    run(sys.executable, "-I", LINUX_SOURCE / "blackfong_ecosystem" / "sync.py", "--finish-linux")
    return []


def finish_linux() -> List[str]:
    """Install the fetched version the same way as the first time. Keeps the data and the kind of install."""
    commit = git(LINUX_SOURCE, "rev-parse", "HEAD")
    if version("linux") == commit:
        print("Linux already has the newest version.")
        return []
    home_boot = _read_json(LINUX_STATE / "bootstrap_stage.json").get("home_boot_enabled") is True
    with tempfile.TemporaryDirectory(prefix="obeos-sync-", dir="/var/tmp") as folder:
        build = (
            "import sys; from pathlib import Path; "
            "from blackfong_ecosystem.obeos_linux import OBEOSLinuxPlatformService as Service; "
            "Service(workspace_root=Path.cwd()).materialize_deployment_bundle(Path(sys.argv[1]))"
        )
        run(sys.executable, "-c", build, folder, cwd=LINUX_SOURCE)
        bootstrap = Path(folder) / "opt" / "obeos" / "bin" / "bootstrap-kubuntu-guest.sh"
        run("bash", bootstrap, "headless" if (LINUX_STATE / "headless").exists() else "safe")
        if home_boot:  # the install goes back to the desktop first
            run("bash", bootstrap, "--activate-home")
    return []


# --- The other system --------------------------------------------------------------------------------------


def _wsl(*arguments: str) -> "subprocess.CompletedProcess[bytes]":
    try:
        return subprocess.run(["wsl.exe", *arguments], capture_output=True)
    except OSError as exc:
        raise SyncError(f"WSL is not available: {exc}") from exc


def sync_linux_from_windows(distro: Optional[str]) -> None:
    if distro is None:
        listed = _wsl("--list", "--quiet").stdout.replace(b"\x00", b"").decode("utf-8", "replace")
        names = [name.strip() for name in listed.splitlines() if name.strip()]
        found = [
            name for name in names
            if not name.startswith("docker-desktop")
            and _wsl("-d", name, "-u", "root", "--", "test", "-x", LINUX_COMMAND).returncode == 0
        ]
        if not found:
            raise SyncError("no Linux in WSL has obeos-sync yet. docs/obeos-sync.md shows how to install it once.")
        if len(found) > 1:
            raise SyncError(f"OBEOS is in more than one Linux ({', '.join(found)}). Choose one with --distro NAME")
        distro = found[0]
    print(f"Updating Linux ({distro}).")
    run("wsl.exe", "-d", distro, "-u", "root", "--", LINUX_COMMAND)


def sync_windows_from_linux() -> None:
    if not WINDOWS_CMD.exists():
        raise SyncError("Windows can only be updated from a Linux that runs inside WSL on the same computer.")
    print("Updating Windows.")
    # Started from C:, because cmd.exe cannot start in a Linux folder.
    run(WINDOWS_CMD, "/c", "obeos-sync", cwd=WINDOWS_CMD.parents[2])


# --- The command ------------------------------------------------------------------------------------------


def _read_json(path: Path) -> dict:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return content if isinstance(content, dict) else {}
    except (OSError, ValueError):
        return {}


def version(system: str) -> Optional[str]:
    """The commit that is installed on this system."""
    if system == "linux":
        return _read_json(LINUX_STATE / "version.json").get("commit")
    return git(Path(__file__).resolve().parents[1], "rev-parse", "HEAD")


def sync_this_system() -> List[str]:
    problems = sync_windows() if THIS_SYSTEM == "windows" else sync_linux()
    # A normal user on Linux started it again as root, and that one has said it already.
    if not problems and (THIS_SYSTEM == "windows" or os.geteuid() == 0):
        installed = version(THIS_SYSTEM)
        print(f"{THIS_SYSTEM.capitalize()} is on {(installed or 'an unknown version')[:7]}.")
    return problems


def main(arguments: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="obeos-sync", description="Bring OBEOS to the newest version on main. Without options: the system you are on."
    )
    parser.add_argument("--linux", action="store_true", help="update the Linux install")
    parser.add_argument("--windows", action="store_true", help="update the Windows install")
    parser.add_argument("--distro", help="which Linux in WSL, when more than one has OBEOS")
    parser.add_argument("--finish-windows", metavar="COMMIT", help=argparse.SUPPRESS)
    parser.add_argument("--finish-linux", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args(arguments)

    steps: List[Callable[[], Optional[List[str]]]] = []
    if options.finish_windows:
        steps = [lambda: finish_windows(Path(__file__).resolve().parents[1], options.finish_windows)]
    elif options.finish_linux:
        steps = [finish_linux]
    else:
        wanted = {name for name in ("windows", "linux") if getattr(options, name)} or {THIS_SYSTEM}
        if THIS_SYSTEM in wanted:
            steps.append(sync_this_system)
        if THIS_SYSTEM == "windows" and "linux" in wanted:
            steps.append(lambda: sync_linux_from_windows(options.distro))
        if THIS_SYSTEM == "linux" and "windows" in wanted:
            steps.append(sync_windows_from_linux)

    failed = False
    for step in steps:  # one system failing does not stop the other
        try:
            problems = step() or []
        except SyncError as exc:
            problems = [str(exc)]
        for problem in problems:
            failed = True
            print(f"obeos-sync: {problem}", file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # keeps these lines in order with those of git and pip
    raise SystemExit(main())
