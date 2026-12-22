"""Gemini provider: connect, model choice, generation with repair, schema fallback, narrative."""
import copy
import json

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as gerrors
from google.genai import types

from app import db
from app.main import app
from app.services import gemini, providers, secrets_store
from tests.test_api import wait_status

GOOD_KEY = "AIza-test-good-key-1234"


class _Pager:
    def __init__(self, items):
        self._items = items

    def __aiter__(self):
        async def gen():
            for i in self._items:
                yield i
        return gen()


class FakeModels:
    def __init__(self, owner):
        self.o = owner

    async def list(self, config=None):
        if self.o.key != GOOD_KEY:
            raise gerrors.ClientError(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                                      "status": "INVALID_ARGUMENT"}})
        names = ["gemini-9.1-flash", "gemini-9.1-pro", "gemini-8-pro", "text-embedding-9", "gemini-9.1-pro-image",
                 "gemini-9.1-flash-lite"]
        return _Pager([types.Model(name=f"models/{n}", display_name=n.upper(), supported_actions=["generateContent"],
                                   input_token_limit=1_000_000, output_token_limit=65536) for n in names])

    async def count_tokens(self, model, contents, config=None):
        self.o.counted.append(model)
        return types.CountTokensResponse(total_tokens=self.o.tokens)

    async def generate_content(self, model, contents, config=None):   # the model probe
        self.o.probed.append(model)
        if model in self.o.gone:
            raise gerrors.ClientError(404, {"error": {"code": 404, "status": "NOT_FOUND", "message":
                f"This model models/{model} is no longer available to new users. Please update your code to use "
                f"models/{self.o.gone[model]} for the latest features and improvements."}})
        if model in self.o.no_quota:
            raise gerrors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message":
                f"You exceeded your current quota. * Quota exceeded for metric: generate_content_free_tier_input_token_count, limit: 0, model: {model}"}})
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=[types.Part(text="hi")]))])

    async def generate_content_stream(self, model, contents, config=None):
        self.o.calls.append({"model": model, "contents": contents, "config": config})
        reply = self.o.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        finish, text = reply
        half = len(text) // 2

        async def gen():
            yield types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text="thinking...", thought=True),
                                                           types.Part(text=text[:half])]))])
            yield types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text=text[half:])]),
                finish_reason=getattr(types.FinishReason, finish))],
                usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=20))
        return gen()


class FakeGemini:
    def __init__(self):
        self.replies: list = []
        self.calls: list = []
        self.counted: list = []
        self.tokens = 1000
        self.key = None
        self.gone: dict[str, str] = {}
        self.no_quota: set[str] = set()
        self.probed: list[str] = []

    def factory(self, key):
        self.key = key
        outer = self

        class C:
            class aio:
                models = FakeModels(outer)
        return C()


@pytest.fixture
def fg(monkeypatch):
    db.migrate()
    f = FakeGemini()
    monkeypatch.setattr(gemini, "client_factory", f.factory)

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(gemini, "_sleep", no_sleep)
    gemini.disconnect()
    gemini._schema_unsupported.clear()
    yield f
    gemini.disconnect()
    secrets_store.delete_setting(providers.SETTING)


@pytest.fixture
def gclient(fg):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def gconnected(gclient):
    r = gclient.post("/api/gemini/connect", json={"api_key": GOOD_KEY})
    assert r.status_code == 200, r.text
    assert gclient.put("/api/providers/active", json={"provider": "gemini"}).status_code == 200
    yield gclient


def test_connect_rejects_bad_key(gclient):
    r = gclient.post("/api/gemini/connect", json={"api_key": "AIza-wrong-key-9999"})
    assert r.status_code == 400 and r.json()["detail"] == "That Gemini API key was rejected."
    assert "wrong" not in r.text


def test_connect_picks_best_text_model_and_hides_key(gclient):
    r = gclient.post("/api/gemini/connect", json={"api_key": GOOD_KEY})
    body = r.json()
    assert body["connected"] and body["model"] == "gemini-9.1-pro"
    ids = [m["id"] for m in body["models"]]
    assert ids == ["gemini-9.1-pro", "gemini-9.1-flash", "gemini-9.1-flash-lite", "gemini-8-pro"]
    assert GOOD_KEY not in r.text and body["key_hint"].endswith("1234")
    st = gclient.get("/api/providers").json()
    assert st["active"] == "claude" and st["gemini"]["connected"]
    assert gclient.put("/api/gemini/model", json={"model": "gemini-9.1-flash"}).json()["model"] == "gemini-9.1-flash"
    assert gclient.put("/api/gemini/model", json={"model": "nope"}).status_code == 400


def test_create_requires_active_provider_connected(gclient):
    gclient.put("/api/providers/active", json={"provider": "gemini"})
    r = gclient.post("/api/dashboards", data={"title": "T", "requirement": "R"})
    assert r.status_code == 409 and "Gemini is not connected" in r.json()["detail"]


def test_generate_with_gemini_repairs_once(gconnected, fg, sample_spec):
    bad = copy.deepcopy(sample_spec)
    bad["metrics"][0]["formula"] = "sum(sales.revnue)"
    fg.replies = [("STOP", json.dumps(bad)), ("STOP", json.dumps(sample_spec))]
    r = gconnected.post("/api/dashboards", data={"title": "Q3", "requirement": "How did Q3 go?"},
                        files=[("files", ("sales.csv", b"month,region,units\n2026-07-01,EU,120\n", "text/csv")),
                               ("files", ("brief.pdf", b"%PDF-1.4 fake", "application/pdf"))])
    assert r.status_code == 202
    d = wait_status(gconnected, r.json()["id"])
    assert d["status"] == "ready", d["error"]
    assert d["spec"]["title"] == sample_spec["title"]

    first, second = fg.calls
    assert first["model"] == "gemini-9.1-pro" and fg.counted[-1] == "gemini-9.1-pro"
    cfg = first["config"]
    assert cfg.response_mime_type == "application/json" and cfg.response_json_schema == gemini.REPORT_SCHEMA
    assert "senior data analyst" in cfg.system_instruction
    parts = first["contents"][0].parts
    assert any(p.inline_data and p.inline_data.mime_type == "application/pdf" for p in parts)
    assert any(p.text and p.text.startswith("ATTACHMENT: sales.csv") for p in parts)
    assert "REQUIREMENT:" in parts[-1].text
    # repair round: model turn with the bad JSON, then the validation errors
    assert [c.role for c in second["contents"]] == ["user", "model", "user"]
    assert "revnue" in second["contents"][2].parts[0].text


def test_schema_rejected_falls_back_to_json_mode(gconnected, fg, sample_spec):
    fg.replies = [gerrors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                      "message": "Invalid JSON payload: response_json_schema anyOf unsupported"}}),
                  ("STOP", json.dumps(sample_spec))]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "ready", d["error"]
    assert fg.calls[0]["config"].response_json_schema is not None
    assert fg.calls[1]["config"].response_json_schema is None


def test_safety_block_and_quota_fail_clearly(gconnected, fg):
    fg.replies = [("SAFETY", "")]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "failed" and "Gemini declined" in d["error"]
    # a short-term rate limit is retried and other models are tried; when all stay limited, fail clearly
    fg.replies = [gerrors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}})
                  for _ in range(9)]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "failed" and "quota" in d["error"].lower()


def test_too_many_tokens(gconnected, fg):
    fg.tokens = 2_000_000
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "failed" and "budget" in d["error"]


def test_narrative_with_gemini(gconnected, fg, sample_spec):
    fg.replies = [("STOP", json.dumps(sample_spec))]
    dash_id = gconnected.post("/api/dashboards", data={"title": "Q3", "requirement": "R"}).json()["id"]
    d = wait_status(gconnected, dash_id)
    text_id = next(w["id"] for s in d["spec"]["sections"] for w in s["widgets"] if w["type"] == "text")
    metric = d["spec"]["metrics"][0]["id"]
    fg.replies = [("STOP", json.dumps({"widgets": [{"id": text_id, "markdown": f"- Now {{{{@{metric}}}}}."}]}))]
    r = gconnected.post(f"/api/dashboards/{dash_id}/narrative", json={"version": d["version"], "values": {}, "basis": {}})
    assert r.status_code == 200, r.text
    assert fg.calls[-1]["config"].response_json_schema == gemini.NARRATIVE_SCHEMA


def test_retired_model_skipped_at_connect_using_googles_suggestion(gclient, fg):
    fg.gone = {"gemini-9.1-pro": "gemini-8-pro"}
    body = gclient.post("/api/gemini/connect", json={"api_key": GOOD_KEY}).json()
    assert body["model"] == "gemini-8-pro"                      # Google's named replacement, tried next
    assert "gemini-9.1-pro" not in [m["id"] for m in body["models"]]
    r = gclient.put("/api/gemini/model", json={"model": "gemini-9.1-pro"})
    assert r.status_code == 400 and "no longer available" in r.json()["detail"]


def test_model_retired_after_connect_switches_before_generating(gconnected, fg, sample_spec):
    assert gconnected.get("/api/providers").json()["gemini"]["model"] == "gemini-9.1-pro"
    from app.services import gemini as g
    g._usable.clear()
    fg.gone = {"gemini-9.1-pro": "gemini-9.1-flash"}
    fg.replies = [("STOP", json.dumps(sample_spec))]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "ready", d["error"]
    assert fg.calls[-1]["model"] == "gemini-9.1-flash"
    assert g.current_model() == "gemini-9.1-flash"

def test_model_without_free_quota_is_skipped(gclient, fg):
    fg.gone = {"gemini-9.1-pro": "gemini-8-pro"}
    fg.no_quota = {"gemini-8-pro"}
    body = gclient.post("/api/gemini/connect", json={"api_key": GOOD_KEY}).json()
    assert body["model"] == "gemini-9.1-flash"
    assert {"gemini-9.1-pro", "gemini-8-pro"}.isdisjoint(m["id"] for m in body["models"])

def _busy():
    return gerrors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE",
                                               "message": "This model is currently experiencing high demand."}})


def test_busy_model_is_retried(gconnected, fg, sample_spec):
    fg.replies = [_busy(), ("STOP", json.dumps(sample_spec))]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "ready", d["error"]
    assert [c["model"] for c in fg.calls] == ["gemini-9.1-pro", "gemini-9.1-pro"]


def test_busy_everywhere_falls_back_then_fails_clearly(gconnected, fg, sample_spec):
    # 3 attempts on the chosen model, then the next model works; the user's choice stays unchanged
    fg.replies = [_busy(), _busy(), _busy(), ("STOP", json.dumps(sample_spec))]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "ready", d["error"]
    assert [c["model"] for c in fg.calls] == ["gemini-9.1-pro"] * 3 + ["gemini-9.1-flash"]
    assert gemini.current_model() == "gemini-9.1-pro"
    # every model busy: a clear failure after 3 models x 3 attempts
    fg.calls.clear()
    fg.replies = [_busy() for _ in range(9)]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "failed" and "overloaded" in d["error"] and "retries" in d["error"]
    assert len(fg.calls) == 9


def test_schema_version_is_an_enum_for_gemini():
    sv = gemini.REPORT_SCHEMA["properties"]["schema_version"]
    assert sv.get("enum") == ["1"] and "const" not in json.dumps(gemini.REPORT_SCHEMA)

def test_dead_models_do_not_use_up_the_fallback_and_busy_is_reported(gconnected, fg, sample_spec):
    """Seen live: after a restart the fallback hit a retired and a no-quota model and reported the wrong error."""
    gemini._unavailable.clear()                       # simulate a fresh process with nothing remembered
    secrets_store.delete_setting(gemini.UNAVAILABLE_SETTING)
    dead404 = gerrors.ClientError(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "no longer available"}})
    no_quota = gerrors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                                   "message": "Quota exceeded ... limit: 0, model: x"}})
    # chosen model busy x3, next (9.1-flash) retired, next (9.1-flash-lite) no quota, then 8-pro busy x3, nothing else
    fg.replies = [_busy(), _busy(), _busy(), dead404, no_quota, _busy(), _busy(), _busy()]
    d = wait_status(gconnected, gconnected.post("/api/dashboards", data={"title": "T", "requirement": "R"}).json()["id"])
    assert d["status"] == "failed" and "overloaded" in d["error"], d["error"]
    assert [c["model"] for c in fg.calls] == (["gemini-9.1-pro"] * 3 + ["gemini-9.1-flash", "gemini-9.1-flash-lite"]
                                              + ["gemini-8-pro"] * 3)
    # remembered across a restart, and hidden from the model menu
    gemini._unavailable.clear()
    remembered = json.loads(secrets_store.get_setting(gemini.UNAVAILABLE_SETTING))
    assert remembered == ["gemini-9.1-flash", "gemini-9.1-flash-lite"]
    menu = [m["id"] for m in gconnected.get("/api/providers?refresh=true").json()["gemini"]["models"]]
    assert "gemini-9.1-flash" not in menu and "gemini-9.1-pro" in menu