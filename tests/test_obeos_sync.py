"""obeos-sync brings this system, and the other one on the same computer, to the newest main."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from blackfong_ecosystem import sync
from blackfong_ecosystem.obeos_linux import OBEOSLinuxPlatformService

REPOSITORY = Path(__file__).resolve().parents[1]


def git(folder: Path, *arguments: str) -> str:
    done = subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(folder: Path, name: str, text: str) -> str:
    (folder / name).write_text(text, encoding="utf-8")
    git(folder, "add", name)
    git(folder, "commit", "-m", name)
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """An OBEOS checkout with a 3000 submodule, one release behind its origin."""
    settings = {
        "user.name": "t", "user.email": "t@example.com", "init.defaultBranch": "main",
        "protocol.file.allow": "always", "core.autocrlf": "false",
    }
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(settings)))
    for number, (key, value) in enumerate(settings.items()):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{number}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{number}", value)
    child, origin, mine = tmp_path / "child", tmp_path / "origin", tmp_path / "mine"
    for folder in (child, origin):
        folder.mkdir()
        git(folder, "init")
    commit(child, "cli.py", "old")
    commit(origin, "README.md", "old")
    git(origin, "submodule", "add", child.as_uri(), "3000-main")
    git(origin, "commit", "-m", "3000")
    git(tmp_path, "clone", "--recurse-submodules", origin.as_uri(), str(mine))
    commit(child, "cli.py", "new")
    git(origin / "3000-main", "pull")
    git(origin, "add", "3000-main")
    git(origin, "commit", "-m", "newer 3000")
    monkeypatch.setattr(sync, "install_package", lambda folder: None)
    return mine


@pytest.fixture
def restarts(monkeypatch):
    seen = []
    monkeypatch.setattr(sync, "restart_hub", lambda: seen.append("hub"))
    return seen


def update(checkout: Path) -> list[str]:
    before = sync.pull_main(checkout)
    return sync.finish_windows(checkout, before)


def test_windows_gets_the_newest_code_and_3000(checkout, restarts):
    assert update(checkout) == []
    assert git(checkout, "rev-parse", "HEAD") == git(checkout, "rev-parse", "origin/main")
    assert (checkout / "3000-main/cli.py").read_text() == "new"
    assert restarts == ["hub"]


def test_nothing_new_leaves_the_hub_running(checkout, restarts):
    update(checkout)
    restarts.clear()
    assert update(checkout) == []
    assert restarts == []


def test_unsaved_work_in_a_component_is_kept_and_reported(checkout, restarts):
    (checkout / "3000-main/cli.py").write_text("my work", encoding="utf-8")
    problems = update(checkout)
    assert (checkout / "3000-main/cli.py").read_text() == "my work"
    assert len(problems) == 1 and "3000-main" in problems[0]


def test_unpushed_commits_in_a_component_are_kept_and_reported(checkout, restarts):
    mine = commit(checkout / "3000-main", "cli.py", "my commit")
    problems = update(checkout)
    assert git(checkout / "3000-main", "rev-parse", "HEAD") == mine
    assert len(problems) == 1 and "3000-main" in problems[0]


def test_another_branch_is_left_alone(checkout):
    git(checkout, "checkout", "-b", "experiment")
    with pytest.raises(sync.SyncError, match="experiment"):
        sync.pull_main(checkout)


def test_your_own_commits_on_main_stop_the_sync(checkout):
    mine = commit(checkout, "README.md", "mine")
    with pytest.raises(sync.SyncError):
        sync.pull_main(checkout)
    assert git(checkout, "rev-parse", "HEAD") == mine


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(sync, "sync_this_system", lambda: seen.append("here") or [])
    monkeypatch.setattr(sync, "sync_linux_from_windows", lambda distro: seen.append(f"linux {distro}"))
    monkeypatch.setattr(sync, "sync_windows_from_linux", lambda: seen.append("windows"))
    return seen


@pytest.mark.parametrize("here, arguments, expected", [
    ("windows", [], ["here"]),
    ("windows", ["--windows"], ["here"]),
    ("windows", ["--linux"], ["linux None"]),
    ("windows", ["--linux", "--distro", "X"], ["linux X"]),
    ("windows", ["--windows", "--linux"], ["here", "linux None"]),
    ("linux", [], ["here"]),
    ("linux", ["--linux"], ["here"]),
    ("linux", ["--windows"], ["windows"]),
    ("linux", ["--windows", "--linux"], ["here", "windows"]),
])
def test_the_flags_choose_the_system(monkeypatch, calls, here, arguments, expected):
    monkeypatch.setattr(sync, "THIS_SYSTEM", here)
    assert sync.main(arguments) == 0
    assert calls == expected


def test_a_normal_linux_user_hands_over_to_root(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(sync, "THIS_SYSTEM", "linux")
    monkeypatch.setattr(sync.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(sync, "run", lambda *command, cwd=None: ran.append(command))
    assert sync.main([]) == 0
    assert ran == [("sudo", "/usr/local/bin/obeos-sync", "--linux")]
    assert capsys.readouterr().out == ""


def test_one_failure_does_not_stop_the_other_system(monkeypatch, calls, capsys):
    def fail():
        raise sync.SyncError("no network")

    monkeypatch.setattr(sync, "THIS_SYSTEM", "windows")
    monkeypatch.setattr(sync, "sync_this_system", fail)
    assert sync.main(["--windows", "--linux"]) == 1
    assert calls == ["linux None"]
    assert "no network" in capsys.readouterr().err


def fake_wsl(monkeypatch, installed: dict[str, bool]):
    """wsl.exe, which answers in UTF-16 on older versions."""
    ran = []

    def run(command, **options):
        ran.append(command)
        if command[1:] == ["--list", "--quiet"]:
            return subprocess.CompletedProcess(command, 0, "\r\n".join(installed).encode("utf-16-le"), b"")
        ready = installed[command[2]] or "test" not in command
        return subprocess.CompletedProcess(command, 0 if ready else 1, b"", b"")

    monkeypatch.setattr(sync.subprocess, "run", run)
    return ran


def test_windows_finds_the_linux_with_obeos(monkeypatch):
    ran = fake_wsl(monkeypatch, {"docker-desktop": False, "Ubuntu-24.04": True, "Ubuntu": False})
    sync.sync_linux_from_windows(None)
    assert ran[-1] == ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--", "/usr/local/bin/obeos-sync"]
    assert not any("docker-desktop" in command for command in ran)


def test_two_linux_installs_need_a_choice(monkeypatch):
    fake_wsl(monkeypatch, {"One": True, "Two": True})
    with pytest.raises(sync.SyncError, match="--distro"):
        sync.sync_linux_from_windows(None)


def test_no_linux_install_is_explained(monkeypatch):
    fake_wsl(monkeypatch, {"Ubuntu": False})
    with pytest.raises(sync.SyncError, match="docs/obeos-sync.md"):
        sync.sync_linux_from_windows(None)


def test_linux_outside_wsl_cannot_reach_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(sync, "WINDOWS_CMD", tmp_path / "cmd.exe")
    with pytest.raises(sync.SyncError, match="WSL"):
        sync.sync_windows_from_linux()


def test_it_runs_without_the_rest_of_obeos():
    """The Linux install runs a copy of this one file with the system's Python."""
    done = subprocess.run([sys.executable, "-I", "-S", str(REPOSITORY / "blackfong_ecosystem/sync.py"), "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--linux" in done.stdout


@pytest.fixture
def bundle(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "3000-main/three_thousand").mkdir(parents=True)
    (workspace / "3000-main/pyproject.toml").write_text("[project]\nname='3000'\nversion='0.2.0'\n", encoding="utf-8")
    (workspace / "blackfong_ecosystem").mkdir()
    (workspace / "blackfong_ecosystem/sync.py").write_text("print('sync')\n", encoding="utf-8")
    OBEOSLinuxPlatformService(workspace_root=workspace).materialize_deployment_bundle(tmp_path / "bundle")
    return tmp_path / "bundle"


def test_the_linux_install_has_the_command(bundle):
    text = (bundle / "opt/obeos/bin/bootstrap-kubuntu-guest.sh").read_text(encoding="utf-8")
    assert (bundle / "opt/obeos/bin/obeos_sync.py").is_file()
    assert "ln -sf /opt/obeos/bin/obeos-sync.sh /usr/local/bin/obeos-sync" in text
    assert "curl unzip git" in text


def test_the_version_is_recorded_only_once_the_install_worked(bundle):
    text = (bundle / "opt/obeos/bin/bootstrap-kubuntu-guest.sh").read_text(encoding="utf-8")
    assert "commit" in json.loads((bundle / "etc/obeos/version.json").read_text(encoding="utf-8"))
    assert '--exclude version.json "$BUNDLE_ROOT/etc/obeos/"' in text
    assert text.index("event_api_answers ||") < text.index("record_version\n", text.index("event_api_answers ||"))


def test_the_windows_command_uses_this_checkout():
    text = (REPOSITORY / "tools/install-sync-command.ps1").read_text(encoding="utf-8")
    assert "obeos-sync.cmd" in text and "blackfong_ecosystem\\sync.py" in text
    # Alone, so that files such as storage.py cannot stand in for Python's own.
    assert '$python`" -I `"$repo' in text
