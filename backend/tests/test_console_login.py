"""Console sign-in via `ant auth login`, with a fake ant that prints a URL and then exits."""
import sys
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import console_login

FAKE_ANT = r'''
import sys, time
mode = sys.argv[1]
print('Creating profile "default".', flush=True)
print("Authorization URL:", flush=True)
print("  https://platform.claude.com/oauth/authorize?client_id=x&state=secret&redirect_uri=http%3A%2F%2Flocalhost%3A1%2Fcallback", flush=True)
print("Waiting for callback on http://localhost:1/callback ...", flush=True)
if mode == "ok":
    time.sleep(0.3); print("Logged in.", flush=True); sys.exit(0)
if mode == "fail":
    time.sleep(0.3); print("timed out waiting for authorization", flush=True); sys.exit(1)
time.sleep(30)  # "hang": wait for cancel
'''


@pytest.fixture
def fake_ant(tmp_path, monkeypatch):
    script = tmp_path / "fake_ant.py"
    script.write_text(FAKE_ANT, encoding="utf-8")
    mode = {"value": "ok"}
    monkeypatch.setattr(console_login, "ant_path", lambda: "fake-ant")
    monkeypatch.setattr(console_login, "login_command", lambda ant: [sys.executable, str(script), mode["value"]])
    console_login._state.update(state="idle", url=None, error=None)
    yield mode
    console_login.cancel()


@pytest.fixture
def api():
    with TestClient(app) as c:
        yield c


def _wait_for(api, states, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        s = api.get("/api/claude/login").json()
        if s["state"] in states:
            return s
        time.sleep(0.1)
    raise AssertionError(f"login never reached {states}: {s}")


def test_login_success(api, fake_ant):
    r = api.post("/api/claude/login")
    assert r.status_code == 200
    body = r.json()
    assert body["state"] in ("waiting", "done")
    assert body["available"] is True
    if body["state"] == "waiting":
        assert body["url"].startswith("https://platform.claude.com/oauth/authorize?")
    assert _wait_for(api, {"done"})["error"] is None


def test_login_failure_message_has_no_url(api, fake_ant):
    fake_ant["value"] = "fail"
    api.post("/api/claude/login")
    s = _wait_for(api, {"failed"})
    assert s["error"] == "timed out waiting for authorization"
    assert "http" not in s["error"]


def test_login_cancel_and_reuse(api, fake_ant):
    fake_ant["value"] = "hang"
    first = api.post("/api/claude/login").json()
    assert first["state"] == "waiting"
    again = api.post("/api/claude/login").json()           # a second click reuses the waiting login
    assert again["url"] == first["url"]
    assert api.delete("/api/claude/login").json()["state"] == "cancelled"


def test_login_unavailable(api, monkeypatch):
    monkeypatch.setattr(console_login, "ant_path", lambda: None)
    assert api.get("/api/claude/login").json()["available"] is False
    s = api.post("/api/claude/login").json()
    assert s["state"] == "failed" and "not installed" in s["error"]


def test_login_refused_from_another_machine(fake_ant):
    with TestClient(app, client=("192.168.1.50", 5000)) as remote:
        assert remote.post("/api/claude/login").status_code == 403
        assert remote.get("/api/claude/login").status_code == 200   # state is readable, starting is not
