"""OPR dashboards: import from the OPR build folder, the dashboard page, the PDF, the Excel export."""
import io
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import db
from app.main import app
from app.services import opr

REAL_SOURCE = Path(__file__).resolve().parents[3] / "OPR-dashboards"
pytestmark = pytest.mark.skipif(not (REAL_SOURCE / "_build" / "manifest.json").exists(), reason="no OPR build folder")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        dates = opr.import_folder(REAL_SOURCE)
        assert "2026-12-21" in dates
        yield c


def test_list_and_view(client):
    items = client.get("/api/oprs").json()
    assert items[0]["date"] >= items[-1]["date"]                       # newest first
    d21 = next(i for i in items if i["date"] == "2026-12-21")
    assert d21["issue"] == 243 and d21["index_lead"]
    page = client.get("/api/oprs/2026-12-21/view")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    body = page.text
    assert "__DATA__" not in body and "OPR December 21, 2026 | Trader dashboard" in body
    assert 'href="/" target="_top">All OPRs' in body and "opr-export" in body
    assert '"pdf":"/api/oprs/2026-12-21/pdf"' in body
    assert 'id="prices"' not in body and "Price tables</a>" not in body        # no Price tables section
    assert "EXCLUDED_SECTIONS" in body


def test_excluded_sections_are_dropped(client):
    o = {"text": {"articles": [{"section": "News"}, {"section": "Feedstocks"}, {"section": " marine fuel "}]}}
    kept = [a for a in o["text"]["articles"]
            if str(a.get("section") or "").strip().lower() not in opr.EXCLUDED_SECTIONS]
    assert kept == [{"section": "News"}]
    conn = db.connect()
    for d in ("2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"):
        if conn.execute("SELECT 1 FROM oprs WHERE date=?", (d,)).fetchone():
            assert all(a["section"] != "Feedstocks" for a in opr.get(conn, d)["text"]["articles"])
    assert client.get("/api/oprs/2026-12-21/pdf").content[:5] == b"%PDF-"
    assert client.get("/api/oprs/2099-01-01/view").status_code == 404


def test_excel_reads_like_the_dashboard(client):
    r = client.post("/api/oprs/2026-12-21/export", json={"target": "download"})
    assert r.status_code == 200, r.text
    name = unquote(r.headers["content-disposition"].split("filename*=UTF-8''")[1])
    assert name == "Platts OPR 2026-12-21 (Issue 243).xlsx"
    wb = load_workbook(io.BytesIO(r.content), rich_text=True)
    names = wb.sheetnames
    assert names[:5] == ["Snapshot", "Impact board", "Analytics", "Market voices", "OPR flow"]
    assert names[-1] == "Glossary"
    assert not {"Price tables", "Feedstocks", "Gas Liquids", "Marine Fuel", "Resid"} & set(names)   # excluded
    o = opr.get(db.connect(), "2026-12-21")
    sections = list(dict.fromkeys(a["section"] for a in o["text"]["articles"]))
    assert names[5:-1] == sections                                      # one sheet per OPR section, in OPR order

    snap = wb["Snapshot"]
    assert snap["A1"].value == "Platts Oilgram Price Report — December 21, 2026"
    labels = [c.value for row in snap.iter_rows() for c in row if c.value == "NYMEX WTI Jan"]
    assert labels
    wti = next(c for row in snap.iter_rows() for c in row if c.value == "NYMEX WTI Jan")
    assert snap.cell(row=wti.row + 1, column=wti.column).value == pytest.approx(81.94)
    assert "▲" in snap.cell(row=wti.row + 2, column=wti.column).number_format

    assert len(wb["Analytics"]._charts) == 3                            # day change, forward curve, differentials
    assert all(len(wb[n]._charts) == 0 for n in names if n != "Analytics")

    # sizing: wrapped text rows get a height, columns get widths from content
    sec = wb[sections[0]]
    assert any((sec.row_dimensions[i].height or 0) > 30 for i in range(1, sec.max_row + 1))
    assert wb["Glossary"].column_dimensions["A"].width > 8

    # story links jump to the article on its section sheet
    impact = wb["Impact board"]
    locs = [c.hyperlink.location for row in impact.iter_rows() for c in row if c.hyperlink and c.hyperlink.location]
    assert len(locs) == len(o["text"]["articles"])
    assert all(loc.split("!")[0].strip("'") in names for loc in locs)


def test_onedrive_export(client, monkeypatch, tmp_path):
    monkeypatch.setattr(db, "ONEDRIVE_DIR", None)
    assert client.post("/api/oprs/2026-12-21/export", json={"target": "onedrive"}).status_code == 409
    monkeypatch.setattr(db, "ONEDRIVE_DIR", tmp_path)
    r = client.post("/api/oprs/2026-12-21/export", json={"target": "onedrive"})
    assert r.status_code == 200, r.text
    saved = Path(r.json()["saved_to"])
    assert saved.parent == tmp_path / "exports" and saved.name.startswith("Platts OPR 2026-12-21 (Issue 243) ")
    load_workbook(saved)
