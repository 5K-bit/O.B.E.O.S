"""The Event API starts by itself, on this computer only, and never fights over its port."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from click.testing import CliRunner

from blackfong_ecosystem import event_api_service
from blackfong_ecosystem.event_api import create_app
from blackfong_ecosystem.event_api_service import EventApiKeeper, event_api_answering
from blackfong_ecosystem.event_queue import EventQueue
from blackfong_ecosystem.hub_port import reserve_port
from blackfong_ecosystem.storage import EventStore

REPOSITORY = Path(__file__).resolve().parents[1]


def free_port() -> int:
    held = reserve_port("127.0.0.1", 0)
    port = held.getsockname()[1]
    held.close()
    return port


def wait_until(condition, seconds: float = 60) -> bool:
    """Generous, because making the two databases took over 10 seconds on a slow Windows runner."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def keepers(tmp_path):
    """Make keepers that use a throwaway event log. The real one can never be cleaned."""
    made = []

    def make(port: int) -> EventApiKeeper:
        def app():
            return create_app(store=EventStore(tmp_path / "events.db"), queue=EventQueue(tmp_path / "queue.db"))

        keeper = EventApiKeeper(port=port, app_factory=app, retry_seconds=0.1)
        made.append(keeper)
        return keeper.start()

    yield make
    for keeper in made:
        print(f"keeper on port {keeper.port}: {keeper.state}")  # pytest shows it when a test fails
        keeper.stop()


@pytest.fixture
def stranger():
    """Another program on the port. It has a /health page too, as EarthGlass does."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_it_serves_events_from_3000(keepers):
    port = free_port()
    keepers(port)
    assert wait_until(lambda: event_api_answering(port))
    envelope = {
        "contract_version": "1.0", "event_id": "11111111-1111-4111-8111-111111111111",
        "event_type": "project3000.selftest.published", "source": "project3000",
        "timestamp": "2026-12-27T00:00:00+00:00", "correlation_id": None, "parent_event_id": None,
        "payload": {"synthetic": True},
    }
    request = Request(f"http://127.0.0.1:{port}/events/v1/publish", data=json.dumps(envelope).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    assert urlopen(request, timeout=5).status == 201
    found = json.load(urlopen(f"http://127.0.0.1:{port}/events/query?source=project3000", timeout=5))
    assert [e["payload"]["obeos_event_v1"]["event_id"] for e in found["events"]] == [envelope["event_id"]]


def test_requests_are_not_logged(keepers, capfd):
    """One that waits asks every few seconds, and that would fill the log."""
    port = free_port()
    keepers(port)
    assert wait_until(lambda: event_api_answering(port))
    assert "GET /health" not in capfd.readouterr().err


def test_a_second_one_waits_and_takes_over(keepers):
    port = free_port()
    first = keepers(port)
    assert wait_until(lambda: event_api_answering(port))
    second = keepers(port)
    assert wait_until(lambda: second.state == "external")
    assert first.state == "serving"
    first.stop()
    assert wait_until(lambda: second.state == "serving" and event_api_answering(port))


def test_a_port_held_by_another_program_is_left_alone(keepers, stranger):
    port = stranger.server_address[1]
    assert not event_api_answering(port)
    keeper = keepers(port)
    assert wait_until(lambda: keeper.state == "port_taken")
    assert urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read() == b'{"status": "ok"}'


def test_a_failure_to_load_is_reported_and_retried(tmp_path):
    attempts = []

    def broken():
        attempts.append(1)
        raise RuntimeError("no database")

    keeper = EventApiKeeper(port=free_port(), app_factory=broken, retry_seconds=0.05).start()
    try:
        assert wait_until(lambda: len(attempts) > 1)
        assert keeper.state == "failed"
    finally:
        keeper.stop()


def test_web_pages_cannot_reach_it_under_another_name(keepers):
    """A web page can point its own domain at 127.0.0.1, and the event log holds every conversation."""
    port = free_port()
    keepers(port)
    assert wait_until(lambda: event_api_answering(port))
    with pytest.raises(HTTPError) as refused:
        urlopen(Request(f"http://127.0.0.1:{port}/events/query", headers={"Host": "attacker.example"}), timeout=5)
    assert refused.value.code == 403


def test_the_hub_runs_it_and_can_be_told_not_to(monkeypatch):
    from blackfong_ecosystem import cli as cli_module
    from blackfong_ecosystem import operational_interfaces

    calls = []

    class Dashboard:
        def __init__(self, **kwargs):
            pass

        def start_dashboard(self, *, before_serving, **kwargs):
            before_serving()
            calls.append("hub")

        def stop_dashboard(self, **kwargs):
            pass

    class Keeper:
        def start(self):
            calls.append("event api")
            return self

        def stop(self):
            calls.append("event api stopped")

    monkeypatch.setattr(operational_interfaces, "WebDashboard", Dashboard)
    monkeypatch.setattr(operational_interfaces, "SessionExplorer", lambda dashboard: None)
    monkeypatch.setattr(operational_interfaces, "AdminControls", lambda dashboard: None)
    monkeypatch.setattr(event_api_service, "EventApiKeeper", Keeper)
    arguments = ["hud", "--host", "127.0.0.1", "--port", str(free_port()), "--no-open-browser"]

    monkeypatch.delenv("BLACKFONG_EVENT_API_ENABLED", raising=False)
    assert CliRunner().invoke(cli_module.cli, arguments).exit_code == 0
    assert calls == ["event api", "hub", "event api stopped"]

    calls.clear()
    monkeypatch.setenv("BLACKFONG_EVENT_API_ENABLED", "false")
    assert CliRunner().invoke(cli_module.cli, arguments).exit_code == 0
    assert calls == ["hub"]


def test_the_command_refuses_a_taken_port(stranger):
    result = subprocess.run(
        [sys.executable, "-m", "blackfong_ecosystem.cli", "event-api", "--port", str(stranger.server_address[1])],
        cwd=REPOSITORY, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 1
    assert "already in use" in result.stderr


def test_the_command_checks_the_address_it_serves():
    """Windows looks up "localhost" as ::1 first, and the web server then uses 127.0.0.1."""
    from blackfong_ecosystem.cli import event_api_command

    host = next(option for option in event_api_command.params if option.name == "host")
    assert host.default == "127.0.0.1"


def test_the_cloud_hub_leaves_it_to_its_own_container():
    """Both cloud containers share the host's network, so the hub would take the port first."""
    hub = (REPOSITORY / "compose.cloud.yaml").read_text(encoding="utf-8").split("obeos-event-api:")[0]
    assert 'BLACKFONG_EVENT_API_ENABLED: "false"' in hub


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows PowerShell")
@pytest.mark.parametrize("name", ["hub_server.ps1", "install-sync-command.ps1"])
def test_windows_powershell_can_read_the_script(name):
    script = REPOSITORY / "tools" / name
    command = (
        "$errors = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile("
        f"'{script}', [ref]$null, [ref]$errors); $errors | ForEach-Object {{ $_.Message }}; exit $errors.Count"
    )
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr


def test_installing_the_hub_tells_3000_where_to_send_events():
    script = (REPOSITORY / "tools" / "hub_server.ps1").read_text(encoding="utf-8")
    assert f'$EventUrl = "{event_api_service.EVENT_URL}"' in script
    assert '[Environment]::SetEnvironmentVariable("OBEOS_EVENT_URL", $EventUrl, "User")' in script
    assert '[Environment]::SetEnvironmentVariable("OBEOS_EVENT_URL", $null, "User")' in script
