"""3000, the camera sentinel, is part of the Linux install, and its camera never starts by itself."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from blackfong_ecosystem.cli import cli
from blackfong_ecosystem.event_api_service import EVENT_URL
from blackfong_ecosystem.obeos_linux import OBEOS_LINUX_REQUIREMENTS, OBEOSLinuxPlatformService

REPOSITORY = Path(__file__).resolve().parents[1]


def make_workspace(root: Path, version: str = "0.2.0") -> Path:
    sentinel = root / "3000-main"
    (sentinel / "three_thousand").mkdir(parents=True)
    (sentinel / "three_thousand" / "cli.py").write_text("app = None\n", encoding="utf-8")
    (sentinel / "pyproject.toml").write_text(f'[project]\nname = "3000"\nversion = "{version}"\n', encoding="utf-8")
    (sentinel / "README.md").write_text("# 3000\n", encoding="utf-8")
    (sentinel / "obeos.manifest.json").write_text("{}\n", encoding="utf-8")
    shutil.copy2(REPOSITORY / "obeos_ecosystem.toml", root / "obeos_ecosystem.toml")
    return root


@pytest.fixture
def bundle(tmp_path):
    workspace = make_workspace(tmp_path / "workspace")
    OBEOSLinuxPlatformService(workspace_root=workspace).materialize_deployment_bundle(tmp_path / "bundle")
    return tmp_path / "bundle"


def bootstrap(bundle: Path) -> str:
    return (bundle / "opt/obeos/bin/bootstrap-kubuntu-guest.sh").read_text(encoding="utf-8")


def test_the_bundle_carries_3000_and_the_component_map(bundle):
    runtime = bundle / "opt/blackfong"
    assert (runtime / "3000-main/three_thousand/cli.py").is_file()
    assert (runtime / "3000-main/pyproject.toml").is_file()
    assert (runtime / "obeos_ecosystem.toml").is_file()


def test_camera_pictures_and_git_data_never_leave_the_computer(tmp_path):
    workspace = make_workspace(tmp_path / "workspace")
    pictures = workspace / "3000-main/data/snapshots"
    pictures.mkdir(parents=True)
    (pictures / "me.jpg").write_bytes(b"private")
    (workspace / "3000-main/.git").write_text("gitdir: ../.git/modules/3000-main\n", encoding="utf-8")
    OBEOSLinuxPlatformService(workspace_root=workspace).materialize_deployment_bundle(tmp_path / "bundle")
    shipped = tmp_path / "bundle/opt/blackfong/3000-main"
    assert sorted(p.name for p in shipped.iterdir()) == ["README.md", "obeos.manifest.json", "pyproject.toml", "three_thousand"]


def test_a_missing_submodule_stops_the_build(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "3000-main").mkdir(parents=True)  # what an uninitialised submodule looks like
    with pytest.raises(RuntimeError, match="git submodule update --init 3000-main"):
        OBEOSLinuxPlatformService(workspace_root=workspace).materialize_deployment_bundle(tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_a_3000_without_a_health_command_stops_the_build(tmp_path):
    workspace = make_workspace(tmp_path / "workspace", version="0.1.0")
    with pytest.raises(RuntimeError, match=r"3000 0\.1\.0.*0\.2\.0"):
        OBEOSLinuxPlatformService(workspace_root=workspace).materialize_deployment_bundle(tmp_path / "bundle")


def test_the_command_explains_a_failed_build(monkeypatch, tmp_path):
    def refuse(self, output):
        raise RuntimeError("3000 is missing")

    monkeypatch.setattr(OBEOSLinuxPlatformService, "materialize_deployment_bundle", refuse)
    result = CliRunner().invoke(cli, ["obeos", "materialize", "--output", str(tmp_path / "bundle")])
    assert result.exit_code == 1
    assert "Error: 3000 is missing" in result.output


def test_the_bootstrap_installs_3000_and_its_system_libraries(bundle):
    text = bootstrap(bundle)
    assert "pip install -c /opt/blackfong/requirements-obeos-linux.txt -e /opt/blackfong/3000-main" in text
    assert "ln -sf /opt/obeos/bin/3000.sh /usr/local/bin/3000" in text
    assert "libgl1 libglib2.0-0t64" in text


def test_new_dependencies_reach_the_linux_install():
    """It installs OBEOS without its dependencies, from a list of its own, so a new one is easily forgotten."""
    def names(requirements):
        return {re.match(r"[A-Za-z0-9_.-]+", line).group().lower() for line in requirements}

    project = tomllib.loads((REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    left_out = {"chromadb", "tokenizers", "networkx", "keyring", "fastapi", "uvicorn", "watchdog", "pytest", "winotify"}
    assert names(project["dependencies"]) - names(OBEOS_LINUX_REQUIREMENTS) == left_out


def test_the_bootstrap_starts_the_event_api(bundle):
    text = bootstrap(bundle)
    assert "systemctl enable obeos-event-api.service" in text
    assert "systemctl restart obeos-event-api.service" in text
    # systemd calls it started before it can answer, so the bootstrap asks it.
    assert "curl -fs http://127.0.0.1:8000/health" in text


def test_the_operator_can_write_to_the_event_log_the_service_opens(bundle):
    """SQLite makes its files writable by their owner only, whatever the umask. So they are made beforehand."""
    text = bootstrap(bundle)
    made = text.index("touch /opt/blackfong/data/events.db /opt/blackfong/data/event_queue.db")
    shared = text.index("chmod -R g+rwX /opt/blackfong/data")
    assert made < text.index("chown -R obeos:obeos") < shared < text.index("systemctl restart obeos-event-api")


def test_the_event_api_unit_is_local_and_unprivileged(bundle):
    unit = (bundle / "etc/systemd/system/obeos-event-api.service").read_text(encoding="utf-8")
    assert "ExecStart=/opt/blackfong/.venv/bin/blackfong event-api --host 127.0.0.1 --port 8000 --wait" in unit
    assert "User=obeos" in unit
    assert "WantedBy=multi-user.target" in unit


def test_nothing_starts_the_camera(bundle):
    for path in [*(bundle / "etc").rglob("*"), *(bundle / "opt/obeos/bin").iterdir()]:
        if path.is_file() and path.suffix != ".md":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"\b3000(\.sh)?\s+(watch|snapshot|status)\b", text), path
    project = next(p for p in tomllib.loads((bundle / "opt/blackfong/obeos_ecosystem.toml").read_text(encoding="utf-8"))["projects"] if p["id"] == "3000")
    assert project["launch_policy"]["autostart"] is False
    assert project["launch_policy"]["approval_required"] is True


@pytest.mark.skipif(sys.platform == "win32", reason="Linux scripts")
@pytest.mark.parametrize("given, expected", [(None, EVENT_URL), ("http://127.0.0.1:9/x", "http://127.0.0.1:9/x"), ("", "")])
def test_the_3000_command_knows_where_to_send_events(bundle, tmp_path, given, expected):
    """An empty value is how the operator turns sending off."""
    real = tmp_path / "3000"
    real.write_text('#!/bin/sh\necho "$OBEOS_EVENT_URL|$*"\n', encoding="utf-8")
    real.chmod(0o755)
    wrapper = tmp_path / "wrapper.sh"
    text = (bundle / "opt/obeos/bin/3000.sh").read_text(encoding="utf-8")
    assert "/opt/blackfong/.venv/bin/3000" in text
    wrapper.write_text(text.replace("/opt/blackfong/.venv/bin/3000", str(real)), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "OBEOS_EVENT_URL"}
    if given is not None:
        env["OBEOS_EVENT_URL"] = given
    done = subprocess.run(["bash", str(wrapper), "health", "--json"], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.strip() == f"{expected}|health --json"


@pytest.mark.skipif(sys.platform == "win32", reason="Linux scripts")
def test_the_scripts_are_valid_bash(bundle):
    for script in (bundle / "opt/obeos/bin").glob("*.sh"):
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_headless_bootstrap_leaves_the_desktop_out(bundle):
    text = bootstrap(bundle)
    assert '"$BOOTSTRAP_STAGE" == "headless"' in text
