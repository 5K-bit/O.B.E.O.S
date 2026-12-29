"""Only this PC and paired devices may use the hub, however the request reaches it."""

from __future__ import annotations

from pathlib import Path

import pytest

from blackfong_ecosystem.file_chat_intents import parse_file_chat_intent
from blackfong_ecosystem.hub_access import PUBLIC_ENDPOINTS, SELF_AUTHORIZED_ENDPOINTS
from blackfong_ecosystem.operational_interfaces import HAS_SOCKETIO
from tests.test_legion_dashboard import build_dashboard, pair_client

LAN = {"REMOTE_ADDR": "192.168.1.50"}
# `tailscale serve` connects from loopback, so only its headers show that the caller is remote.
TAILSCALE = {
    "HTTP_HOST": "pc.example.ts.net:8443",
    "HTTP_X_FORWARDED_FOR": "100.64.0.9",
    "HTTP_X_FORWARDED_PROTO": "https",
}
REMOTE = {
    "lan": LAN,
    "tailscale": TAILSCALE,
    "forwarded_with_local_host": {"HTTP_X_FORWARDED_FOR": "100.64.0.9"},
    "rebound_dns_name": {"HTTP_HOST": "attacker.example:8088"},
}


@pytest.fixture()
def dashboard(tmp_path: Path):
    return build_dashboard(tmp_path)


@pytest.mark.parametrize("environ", REMOTE.values(), ids=REMOTE.keys())
def test_unpaired_remote_requests_are_refused(dashboard, environ, tmp_path):
    client = dashboard.app.test_client()
    folder = tmp_path / "private"
    folder.mkdir()

    assert client.get("/api/files/roots", environ_overrides=environ).status_code == 401
    assert client.post("/api/files/roots", json={"path": str(folder)}, environ_overrides=environ).status_code == 401
    assert client.post("/api/files/read", json={"path": "README.md"}, environ_overrides=environ).status_code == 401
    assert client.post("/api/chat", json={"message": "hi"}, environ_overrides=environ).status_code == 401
    assert client.get("/api/sessions", environ_overrides=environ).status_code == 401
    assert client.get("/api/live/stream", environ_overrides=environ).status_code == 401


def test_every_route_but_pairing_refuses_unpaired_remote_requests(dashboard):
    # Never run the real handlers here: some of them launch programs or start sensors.
    for endpoint in dashboard.app.view_functions:
        if endpoint not in SELF_AUTHORIZED_ENDPOINTS:
            dashboard.app.view_functions[endpoint] = lambda **_: "reached"
    client = dashboard.app.test_client()
    open_routes = []
    for rule in dashboard.app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS:
            continue
        url = rule.rule
        for argument in rule.arguments:
            url = url.replace(f"<{argument}>", "x").replace(f"<path:{argument}>", "x")
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            status = client.open(url, method=method, environ_overrides=LAN).status_code
            if status not in ({302} if rule.endpoint == "dashboard" else {401}):
                open_routes.append((method, url, status))
    assert open_routes == []


def test_unpaired_remote_browser_is_sent_to_pairing(dashboard):
    client = dashboard.app.test_client()
    response = client.get("/hud", environ_overrides=TAILSCALE)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/legion")
    assert client.get("/legion", environ_overrides=TAILSCALE).status_code == 200


@pytest.mark.parametrize("environ", [LAN, TAILSCALE], ids=["lan", "tailscale"])
def test_paired_device_works_with_cookie_or_header(dashboard, environ):
    browser = dashboard.app.test_client()
    token = dashboard.legion_auth.current_pairing_token(create=True)
    paired = browser.post("/api/legion/pair", json={"token": token}, environ_overrides=environ)
    session_id = paired.get_json()["session_id"]
    assert browser.get("/api/files/roots", environ_overrides=environ).status_code == 200

    app = dashboard.app.test_client(use_cookies=False)
    headers = {"X-Legion-Session": session_id}
    assert app.get("/api/files/roots", headers=headers, environ_overrides=environ).status_code == 200
    assert app.get("/api/files/roots", headers={"X-Legion-Session": "wrong"}, environ_overrides=environ).status_code == 401


def test_device_agent_token_still_works_remotely(dashboard):
    client = dashboard.app.test_client()
    token = dashboard.legion_auth.expected_agent_token()
    headers = {"X-Blackfong-Agent-Token": token}
    assert client.get("/api/metrics", headers=headers, environ_overrides=LAN).status_code == 200
    # Older agents send the token in the body of a report.
    report = client.post("/api/devices/sentinel/report", json={"token": token, "report": {}}, environ_overrides=LAN)
    assert report.status_code == 200


def test_programs_on_this_pc_need_no_pairing(dashboard):
    client = dashboard.app.test_client()
    for host in ("127.0.0.1:8088", "localhost:8088", "[::1]:8088"):
        assert client.get("/api/files/roots", headers={"Host": host}).status_code == 200
    assert client.get("/hud").status_code == 200


def test_other_websites_cannot_use_the_hub_through_the_pc_browser(dashboard):
    client = dashboard.app.test_client()
    host = {"Host": "127.0.0.1:8088"}
    for extra in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
        assert client.get("/api/files/roots", headers={**host, **extra}).status_code == 403
    for origin in ("http://127.0.0.1:8088", "http://localhost:5173"):
        assert client.get("/api/files/roots", headers={**host, "Origin": origin}).status_code == 200


@pytest.mark.skipif(not HAS_SOCKETIO, reason="flask-socketio is not installed")
def test_live_socket_follows_the_same_rule(dashboard):
    def connects(headers):
        client = dashboard.socketio.test_client(dashboard.app, headers=headers, flask_test_client=None)
        connected = client.is_connected()
        if connected:
            client.disconnect()
        return connected

    remote = {"Host": "pc.example.ts.net:8443", "X-Forwarded-For": "100.64.0.9"}
    assert not connects(remote)
    assert not connects({"Origin": "https://evil.example"})
    session_id = pair_client(dashboard.app.test_client(), dashboard)["session_id"]
    assert connects({**remote, "X-Legion-Session": session_id})


CODE = "```python\nwith open('data/notes.txt') as f:\n    save(f)\n# list roots, then approve root C:\\Users\n```"


@pytest.mark.parametrize(
    "message",
    [
        f"What does this do?\n\nFile main.py:\n{CODE}",
        "What does this do?\n````\n```\nopen 'a/b.txt'\n```\nshow roots\n````",
        "What does this do?\n```\nopen 'a/b.txt'",
    ],
    ids=["fenced", "nested_fence", "unclosed_fence"],
)
def test_attached_code_is_not_a_file_command(message):
    assert parse_file_chat_intent(message) is None


def test_file_commands_outside_code_still_work():
    assert parse_file_chat_intent("read `src/main.py`").action == "read"
    intent = parse_file_chat_intent("Create file `notes.py` with this:\n```python\nprint('a/b')\n```")
    assert (intent.action, intent.path, intent.proposed_content) == ("propose", "notes.py", "print('a/b')")
