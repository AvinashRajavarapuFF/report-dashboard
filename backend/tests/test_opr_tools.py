"""The OPR tools (../opr) and the app's side of them: where the OPR folder is, the reload endpoint, the dashboard
settings (contract months), the quote check and the manifest. Uses small made-up data, no Platts files."""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import opr_paths
from app.main import app
from app.services import opr

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "opr"))

import make_cur  # noqa: E402
from check import Haystack, quote_fragments  # noqa: E402
from oprlib import folder  # noqa: E402

D = "2027-01-04"
LBL = "Jan 4"


def test_opr_folder_order(monkeypatch, tmp_path):
    monkeypatch.setenv("REPORT_OPR_SOURCE", str(tmp_path / "custom"))
    assert opr_paths.opr_folder() == tmp_path / "custom"
    monkeypatch.delenv("REPORT_OPR_SOURCE")
    monkeypatch.setattr(opr_paths, "REPO", tmp_path / "repo")
    monkeypatch.setattr(opr_paths.db, "ONEDRIVE_DIR", tmp_path / "OneDrive" / "ReportDashboard")
    assert opr_paths.opr_folder() == tmp_path / "OneDrive" / "ReportDashboard" / "OPR"
    monkeypatch.setattr(opr_paths.db, "ONEDRIVE_DIR", None)
    assert opr_paths.opr_folder() == opr_paths.db.DATA_DIR / "OPR"
    (tmp_path / "OPR-dashboards" / "_build").mkdir(parents=True)          # the original setup, next to the repo
    assert opr_paths.opr_folder() == tmp_path / "OPR-dashboards"


def fut(name, months, start=80.0):
    return {"name": f"Futures settlements, {LBL} - {name}", "page": 40, "group": "Futures", "unit": "$/barrel",
            "rows": [{"name": m, "code": f"X{i}", "value": start + i, "low": None, "high": None, "change": 0.5,
                      "unit": None, "note": None} for i, m in enumerate(months)] +
                    [{"name": "Total", "code": "XT", "value": None, "low": None, "high": None, "change": None,
                      "unit": None, "note": "Vol 1"}]}


def prices(wti=("Feb 27", "Mar 27"), rbob=("Jan 27", "Feb 27")):
    return {"issue_date": D, "glossary_terms": [], "tables": [
        fut("CRUDE A", wti), fut("GASOLINE B", rbob, 2.4),
        {"name": "Daily OPEC basket price", "page": 30, "group": "Crude", "unit": "$/barrel",
         "rows": [{"name": "OPEC basket 31Dec", "code": "OP", "value": 70.1, "low": None, "high": None, "change": 0.2,
                   "unit": None, "note": None}]},
        {"name": "EIA weekly summary, Dec 30 - Total US stocks (million barrels)", "page": 20, "group": "Fundamentals",
         "unit": "million barrels", "rows": []},
        {"name": f"Spot tanker rates, {LBL} - Dirty", "page": 41, "group": "Freight", "unit": "WS", "rows": []},
    ]}


LAYOUT = {
    "kpis": [{"label": "Crude A {m}", "ref": {"t": "Futures settlements, {date} - CRUDE A", "rx": "{MON} \\d\\d", "n": 1}},
             {"label": "OPEC basket ({day})", "ref": {"t": "Daily OPEC basket price", "rx": "OPEC basket .*", "n": 1}}],
    "changeChart": [],
    "spreads": [
        {"label": "Crack ({m})", "sameMonth": True, "legs": [
            {"ref": {"t": "Futures settlements, {date} - GASOLINE B", "rx": "{MON} \\d\\d", "n": 1}, "mult": 42,
             "sign": 1, "short": "B {m}"},
            {"ref": {"t": "Futures settlements, {date} - CRUDE A", "rx": "{MON} \\d\\d", "n": 1}, "sign": -1,
             "short": "A {m}"}]},
        {"label": "A {m0} − {m1}", "note": "{m0} over {m1}", "legs": [
            {"ref": {"t": "Futures settlements, {date} - CRUDE A", "rx": "{MON} \\d\\d", "n": 1}, "sign": 1},
            {"ref": {"t": "Futures settlements, {date} - CRUDE A", "rx": "{MON} \\d\\d", "n": 2}, "sign": -1}]},
    ],
    "curves": [{"name": "A", "pts": [{"x": "{m}", "ref": {"t": "Futures settlements, {date} - CRUDE A",
                                                          "rx": "{MON} \\d\\d", "n": n}} for n in (1, 2)]}],
}


def test_dashboard_settings_follow_contract_months():
    cur, log, problems = make_cur.make(D, LAYOUT, prices(), {"items": []}, {"indexLead": ["x"], "lead": [], "watch": []})
    assert problems == []
    assert cur["kpis"][0]["label"] == "Crude A Feb" and cur["kpis"][0]["ref"]["r"] == "Feb 27"
    assert cur["kpis"][1] == {"label": "OPEC basket (Dec 31)", "ref": {"t": "Daily OPEC basket price",
                                                                     "r": "OPEC basket 31Dec"}}
    crack, m1m2 = cur["spreads"]
    # the crack's gasoline leg joins crude's front month (Feb), not gasoline's own front month (Jan)
    assert [leg["ref"]["r"] for leg in crack["legs"]] == ["Feb 27", "Feb 27"]
    assert crack["label"] == "Crack (Feb)" and [leg["short"] for leg in crack["legs"]] == ["B Feb", "A Feb"]
    assert "sameMonth" not in crack
    assert m1m2["label"] == "A Feb − Mar" and m1m2["note"] == "Feb over Mar"
    assert [p["x"] for p in cur["curves"][0]["pts"]] == ["Feb", "Mar"]
    assert cur["eiaTable"].startswith("EIA weekly summary") and cur["freightTable"].endswith("- Dirty")
    assert cur["indexLead"] == ["x"]


def test_gasoline_expiry_keeps_the_crack_on_crude_month():
    cur, _, problems = make_cur.make(D, LAYOUT, prices(rbob=("Feb 27", "Mar 27")), {}, {})
    assert problems == []
    assert [leg["ref"]["r"] for leg in cur["spreads"][0]["legs"]] == ["Feb 27", "Feb 27"]   # not Mar


def test_missing_price_is_reported():
    p = prices()
    p["tables"][0]["rows"] = p["tables"][0]["rows"][:1] + p["tables"][0]["rows"][-1:]       # only one month left
    _, _, problems = make_cur.make(D, LAYOUT, p, {}, {})
    assert any("row 2 matching" in x for x in problems)


def test_quote_check_allows_page_breaks_only():
    pages = ["Lead story. “The market is tight and \n©2027 Example Inc. Any unauthorized use\n12\n"
             "Platts Oilgram Price Report January 4, 2027\nbuyers are waiting for March cargoes,” she said.",
             "Other text (continued on page 9)", "...from page 1 and refiners have cut runs further this week.",
             "C\u00f4te d\u2019Ivoire\u2019s energy security improves."]
    h = Haystack(pages)
    assert h.has("The market is tight and buyers are waiting for March cargoes,")
    assert not h.has("The market is tight and sellers are waiting for March cargoes,")
    assert h.has("Cote d'Ivoire's energy security")                                   # accents and quote marks
    assert not h.has("buyers are waiting for March cargoes, The market is tight and")      # order matters
    assert quote_fragments("“We will grow ... in 2028,”") == ["We will grow", "in 2028"]


def test_manifest_layout_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(folder, "BUILD", tmp_path)
    m = {"portal": "https://example.invalid", "oprs": [
        {"date": "2027-01-05", "dateLabel": "January 5, 2027", "volume": 105, "issue": 3, "pdf": "pdf/b.pdf",
         "text": "t2", "data": "d2", "cur": "c2"},
        {"date": "2027-01-04", "dateLabel": "January 4, 2027", "volume": 105, "issue": 2, "pdf": "pdf/a.pdf",
         "text": "t1", "data": "d1", "cur": "c1"}]}
    folder.save_manifest(m)
    back = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert [o["date"] for o in back["oprs"]] == ["2027-01-04", "2027-01-05"]           # sorted by date
    assert back["oprs"][0] == m["oprs"][1]
    assert folder.date_label("2027-01-04") == "January 4, 2027" and folder.issue_label("2027-01-04") == "Jan 4"


def test_reload_imports_new_issues(monkeypatch, tmp_path):
    build = tmp_path / "_build"
    (build / "data").mkdir(parents=True)
    text = {"issue": {"date": D, "volume": 105, "issue": 2}, "charts": [], "glossary_terms": [],
            "articles": [{"section": "News", "title": "Example story", "pages": [1], "region": "Global",
                          "impact": "low", "impact_reason": "r", "opr_bullets": [], "key_points": ["k"],
                          "prices": [], "quotes": [], "trader_watch": []}]}
    cur, _, _ = make_cur.make(D, LAYOUT, prices(), {"items": []},
                              {"indexLead": ["Example lead"], "lead": ["l"], "watch": []})
    (build / "data" / f"text_{D}.json").write_text(json.dumps(text), encoding="utf-8")
    (build / "data" / f"prices_{D}.json").write_text(json.dumps(prices()), encoding="utf-8")
    (build / f"cur_{D}.json").write_text(json.dumps(cur), encoding="utf-8")
    monkeypatch.setattr(folder, "BUILD", build)
    folder.save_manifest({"oprs": [{"date": D, "dateLabel": "January 4, 2027", "volume": 105, "issue": 2,
                                    "pdf": f"pdf/OPR_{D}.pdf", "text": f"data/text_{D}.json",
                                    "data": f"data/prices_{D}.json", "cur": f"cur_{D}.json"}]})
    with TestClient(app) as c:
        monkeypatch.setattr(opr, "SOURCE_DIR", tmp_path)
        r = c.post("/api/oprs/reload")
        assert r.status_code == 200, r.text
        assert r.json() == {"imported": [D], "folder": str(tmp_path)}
        assert c.post("/api/oprs/reload").json()["imported"] == []                 # unchanged folder: nothing to do
        item = next(o for o in c.get("/api/oprs").json() if o["date"] == D)
        assert item["issue"] == 2 and item["index_lead"] == ["Example lead"]
        page = c.get(f"/api/oprs/{D}/view")
        assert page.status_code == 200 and "Example story" in page.text
        assert c.get("/api/storage").json()["opr_folder"] == str(tmp_path)


def test_reload_reports_a_bad_folder(monkeypatch, tmp_path):
    (tmp_path / "_build").mkdir()
    (tmp_path / "_build" / "manifest.json").write_text("{not json", encoding="utf-8")
    with TestClient(app) as c:
        monkeypatch.setattr(opr, "SOURCE_DIR", tmp_path)
        r = c.post("/api/oprs/reload")
    assert r.status_code == 500 and "Could not import the OPR folder" in r.json()["detail"]


@pytest.mark.parametrize("name", ["fetch.py", "prices.py", "pdf_text.py", "check.py", "make_cur.py", "finish.py",
                                  "open_app.py"])
def test_tools_explain_themselves(name):
    doc = (REPO / "opr" / name).read_text(encoding="utf-8").split('"""')[1]
    assert "python opr/" in doc
