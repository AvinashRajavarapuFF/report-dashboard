"""API tests with a mocked Claude API (httpx2 MockTransport): no network, no tokens spent."""
import copy
import json
import time

import httpx2
import pytest
from anthropic import AsyncAnthropic
from fastapi.testclient import TestClient

from app.main import app
from app.services import claude


class FakeClaude:
    """Scripted responses for /v1/messages; records request bodies."""

    def __init__(self):
        self.replies: list[tuple[str, str]] = []  # (stop_reason, text)
        self.requests: list[dict] = []
        self.valid_key = "sk-ant-good-key-123456"

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        auth = request.headers.get("authorization", "")
        key = request.headers.get("x-api-key") or (auth[7:] if auth.startswith("Bearer ") else None)
        if key != self.valid_key:
            return httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        if path.startswith("/v1/models/"):
            return httpx2.Response(200, json={"id": claude.MODEL, "type": "model", "display_name": "Claude Opus 5.5",
                                              "created_at": "2026-01-01T00:00:00Z"})
        if path == "/v1/messages/count_tokens":
            return httpx2.Response(200, json={"input_tokens": 4321})
        if path == "/v1/messages":
            body = json.loads(request.content)
            self.requests.append({"body": body, "headers": dict(request.headers)})
            stop, text = self.replies.pop(0)
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_sse(stop, text))
        return httpx2.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": path}})


def _sse(stop: str, text: str) -> bytes:
    def ev(name, data):
        return f"event: {name}\ndata: {json.dumps(data)}\n\n"
    out = ev("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": claude.MODEL, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})
    out += ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
    for i in range(0, len(text), 400):
        out += ev("content_block_delta", {"type": "content_block_delta", "index": 0,
                                          "delta": {"type": "text_delta", "text": text[i:i + 400]}})
    out += ev("content_block_stop", {"type": "content_block_stop", "index": 0})
    out += ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                "usage": {"output_tokens": 100}})
    out += ev("message_stop", {"type": "message_stop"})
    return out.encode()


@pytest.fixture
def fake(monkeypatch):
    f = FakeClaude()
    monkeypatch.setattr(claude, "client_factory", lambda key: AsyncAnthropic(
        api_key=key or "missing", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(f.handler)), max_retries=0))
    claude.evict_clients()
    yield f
    claude.evict_clients()


@pytest.fixture
def client(fake):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def connected(client, fake):
    r = client.post("/api/claude/connect", json={"api_key": fake.valid_key})
    assert r.status_code == 200, r.text
    yield client
    client.delete("/api/claude/connect")


def wait_status(client, dash_id, want=("ready", "failed"), timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        d = client.get(f"/api/dashboards/{dash_id}").json()
        if d["status"] in want:
            return d
        time.sleep(0.05)
    raise AssertionError(f"timeout waiting for {want}: {d['status']}")


# ---------------------------------------------------------------- tests

def test_seed_and_list(client):
    r = client.get("/api/dashboards")
    assert r.status_code == 200
    items = r.json()["items"]
    assert any(i["title"].startswith("Sample") for i in items)
    assert set(items[0]) == {"id", "title", "status", "summary", "preview", "updated_at"}


def test_claude_connect_flow(client, fake):
    st = client.get("/api/claude/status?refresh=true").json()
    assert st["connected"] is False
    bad = client.post("/api/claude/connect", json={"api_key": "sk-ant-wrong-key-999999"})
    assert bad.status_code == 400 and "sk-ant-wrong" not in bad.text
    ok = client.post("/api/claude/connect", json={"api_key": fake.valid_key}).json()
    assert ok == {"connected": True, "source": "api_key", "key_hint": "sk-ant-…3456"}
    st = client.get("/api/claude/status").json()
    assert st["connected"] and st["source"] == "api_key" and fake.valid_key not in json.dumps(st)
    assert client.delete("/api/claude/connect").status_code == 204
    assert client.get("/api/claude/status").json()["connected"] is False


def test_create_requires_connection(client):
    r = client.post("/api/dashboards", data={"title": "T", "requirement": "R"})
    assert r.status_code == 409


def test_patch_versions_and_conflict(client, sample_spec):
    dash = client.get("/api/dashboards").json()["items"][0]
    d = client.get(f"/api/dashboards/{dash['id']}").json()
    v = d["version"]
    etag = client.get(f"/api/dashboards/{dash['id']}").headers["etag"]
    assert client.get(f"/api/dashboards/{dash['id']}", headers={"If-None-Match": etag}).status_code == 304

    spec = copy.deepcopy(d["spec"])
    spec["datasets"][0]["rows"][0][2] = 200
    r = client.patch(f"/api/dashboards/{dash['id']}", json={"version": v, "spec": spec,
                                                             "preview": [{"label": "Net", "value": "$1"}]})
    assert r.status_code == 200 and r.json()["version"] == v + 1
    stale = client.patch(f"/api/dashboards/{dash['id']}", json={"version": v, "title": "x"})
    assert stale.status_code == 409 and stale.json()["current_version"] == v + 1

    bad = copy.deepcopy(spec)
    bad["metrics"][0]["formula"] = "sum(sales.nope)"
    r = client.patch(f"/api/dashboards/{dash['id']}", json={"version": v + 1, "spec": bad})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "metrics[0].formula"

    vers = client.get(f"/api/dashboards/{dash['id']}/versions").json()
    assert [x["reason"] for x in vers[:2]] == ["edit", "generated"]
    r = client.post(f"/api/dashboards/{dash['id']}/versions/{vers[1]['version']}/restore", json={"version": v + 1})
    assert r.status_code == 200
    d2 = client.get(f"/api/dashboards/{dash['id']}").json()
    assert d2["spec"]["datasets"][0]["rows"][0][2] == 120 and d2["version"] == v + 2

    listed = client.get("/api/dashboards").json()["items"]
    assert any(i["preview"] == [{"label": "Net", "value": "$1"}] for i in listed)


def test_generate_repair_ready_and_sse(connected, fake, sample_spec):
    bad = copy.deepcopy(sample_spec)
    bad["metrics"][0]["formula"] = "sum(sales.revnue)"
    fake.replies = [("end_turn", json.dumps(bad)), ("end_turn", json.dumps(sample_spec))]
    r = connected.post("/api/dashboards", data={"title": "Q3", "requirement": "How did Q3 go?"},
                       files=[("files", ("sales.csv", b"month,region,units\n2026-07-01,EU,120\n", "text/csv"))])
    assert r.status_code == 202
    dash_id = r.json()["id"]
    d = wait_status(connected, dash_id)
    assert d["status"] == "ready", d["error"]
    assert d["spec"]["title"] == "Q3 Sales Review"
    assert d["attachments"][0]["filename"] == "sales.csv"

    first, second = fake.requests
    body = first["body"]
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 64000 and body["stream"] is True
    assert body["output_config"]["effort"] == "high"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in first["headers"]["anthropic-beta"]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in body and "temperature" not in body
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "document" and content[0]["title"] == "sales.csv"
    assert content[-1]["text"].startswith("TITLE: Q3")
    # repair round: assistant turn echoed, then the error list
    msgs = second["body"]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert "metrics[0].formula: unknown column sales.revnue" in msgs[2]["content"]

    with connected.stream("GET", f"/api/dashboards/{dash_id}/events") as s:
        text = "".join(s.iter_text())
    assert "event: ready" in text


def test_generate_refusal_fails(connected, fake):
    fake.replies = [("refusal", "")]
    r = connected.post("/api/dashboards", data={"title": "X", "requirement": "Y"})
    d = wait_status(connected, r.json()["id"])
    assert d["status"] == "failed" and d["error"] == "Claude declined this request."
    assert d["spec"] is None


def test_generate_twice_invalid_fails(connected, fake, sample_spec):
    bad = copy.deepcopy(sample_spec)
    bad["metrics"][0]["formula"] = "sum(sales.revnue)"
    fake.replies = [("end_turn", json.dumps(bad)), ("end_turn", json.dumps(bad))]
    r = connected.post("/api/dashboards", data={"title": "X", "requirement": "Y"})
    d = wait_status(connected, r.json()["id"])
    assert d["status"] == "failed" and "did not pass validation" in d["error"]


def test_unsupported_upload(connected):
    r = connected.post("/api/dashboards", data={"title": "X", "requirement": "Y"},
                       files=[("files", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 415


def test_regenerate_narrative_duplicate_delete(connected, fake, sample_spec):
    fake.replies = [("end_turn", json.dumps(sample_spec))]
    dash_id = connected.post("/api/dashboards", data={"title": "Q3", "requirement": "R"},
                             files=[("files", ("a.txt", b"hello", "text/plain"))]).json()["id"]
    d = wait_status(connected, dash_id)

    fake.replies = [("end_turn", json.dumps({"widgets": [
        {"id": "txt_summary", "markdown": "- Revenue now {{@total_revenue}}."},
        {"id": "txt_summary_x", "markdown": "ignored"}]}))]
    r = connected.post(f"/api/dashboards/{dash_id}/narrative",
                       json={"version": d["version"], "values": {"total_revenue": "$27,175"},
                             "basis": {"total_revenue": 27175}})
    assert r.status_code == 200, r.text
    out = r.json()
    md = [w for w in out["spec"]["sections"][0]["widgets"] if w["id"] == "txt_summary"][0]["markdown"]
    assert md == "- Revenue now {{@total_revenue}}."
    assert fake.requests[-1]["body"]["output_config"]["effort"] == "low"
    assert "total_revenue: $27,175" in fake.requests[-1]["body"]["messages"][0]["content"]

    fake.replies = [("end_turn", json.dumps(sample_spec))]
    r = connected.post(f"/api/dashboards/{dash_id}/regenerate", json={"extra_instruction": "Focus on EU"})
    assert r.status_code == 202
    d = wait_status(connected, dash_id)
    assert d["status"] == "ready"
    assert "EXTRA INSTRUCTION:\nFocus on EU" in fake.requests[-1]["body"]["messages"][0]["content"][-1]["text"]

    dup = connected.post(f"/api/dashboards/{dash_id}/duplicate")
    assert dup.status_code == 201
    d2 = connected.get(f"/api/dashboards/{dup.json()['id']}").json()
    assert d2["title"] == "Q3 (copy)" and d2["spec"] == d["spec"] and d2["attachments"][0]["filename"] == "a.txt"

    assert connected.delete(f"/api/dashboards/{dash_id}").status_code == 204
    assert connected.get(f"/api/dashboards/{dash_id}").status_code == 404


def test_list_pagination_and_search(client):
    for i in range(3):
        client.post(f"/api/dashboards/{client.get('/api/dashboards').json()['items'][0]['id']}/duplicate")
    page1 = client.get("/api/dashboards?limit=2").json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = client.get(f"/api/dashboards?limit=2&cursor={page1['next_cursor']}").json()
    assert not {i["id"] for i in page1["items"]} & {i["id"] for i in page2["items"]}
    assert client.get("/api/dashboards?q=zzz_nothing").json()["items"] == []
    assert client.get("/api/dashboards?q=%25").json()["items"] == []
