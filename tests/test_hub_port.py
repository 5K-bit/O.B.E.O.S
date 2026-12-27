"""Only one hub may hold a port, so nobody can end up talking to a second, older copy."""

import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from blackfong_ecosystem.hub_port import PortTaken, refuse_shared_port, reserve_port

REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture
def running_hub():
    """A listener opened the way older hubs open theirs, which is what lets Windows share the port."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen()
    yield server.getsockname()[1]
    server.close()


def test_a_taken_port_is_refused(running_hub):
    with pytest.raises(PortTaken, match="already in use"):
        reserve_port("127.0.0.1", running_hub)


def test_a_reserved_port_can_be_served_once_it_is_let_go():
    held = reserve_port("127.0.0.1", 0)
    port = held.getsockname()[1]
    held.close()
    reserve_port("127.0.0.1", port).close()


def test_the_web_server_fails_instead_of_sharing(running_hub, monkeypatch):
    serving = pytest.importorskip("werkzeug.serving")
    # Undone after the test; the function itself changes it for the life of the program.
    monkeypatch.setattr(serving.BaseWSGIServer, "allow_reuse_address", serving.BaseWSGIServer.allow_reuse_address)
    refuse_shared_port()
    with pytest.raises((SystemExit, OSError)):
        serving.make_server("127.0.0.1", running_hub, lambda environ, start_response: [])


def test_the_hub_command_stops_before_loading_anything(running_hub):
    result = subprocess.run(
        [sys.executable, "-m", "blackfong_ecosystem.cli", "hud", "--port", str(running_hub), "--no-open-browser"],
        cwd=REPOSITORY, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 1
    assert "Not starting a second one" in result.stderr
    assert "THOUGHTGLASS HUD" not in result.stdout


def test_only_the_hub_script_starts_the_hub():
    starts_a_hub = re.compile(r'"hud"')
    tools = REPOSITORY / "tools"
    assert starts_a_hub.search((tools / "hub_server.ps1").read_text(encoding="utf-8"))
    assert not starts_a_hub.search((tools / "frame_server.ps1").read_text(encoding="utf-8"))


@pytest.mark.parametrize("script", ["hub_server.ps1", "frame_server.ps1"])
def test_background_tasks_open_no_window(script):
    """Windows Terminal shows a window for powershell.exe, and closing it ended the script."""
    text = (REPOSITORY / "tools" / script).read_text(encoding="utf-8")
    assert '-Execute "$env:SystemRoot\\System32\\conhost.exe"' in text and "--headless powershell.exe" in text
