"""Excel export: workbook structure, number formats, text safety, version check, OneDrive save."""
import io
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import db
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _dashboard(client) -> dict:
    items = client.get("/api/dashboards?limit=100").json()["items"]
    for it in items:
        d = client.get(f"/api/dashboards/{it['id']}").json()
        if d["spec"] and d["status"] != "generating":
            return d
    pytest.skip("no dashboard with a report")


def _body(d: dict, target: str = "download", **over) -> dict:
    spec = d["spec"]
    widgets = []
    for sec in spec["sections"]:
        for w in sec["widgets"]:
            x = {"id": w["id"], "section": sec["title"], "type": w["type"], "title": w["title"],
                 "metric_id": w.get("metric_id"), "chart_type": w.get("chart_type"), "dataset_id": w.get("dataset_id")}
            if w["type"] == "chart":
                x.update(headers=["Month", "EU", "US"], rows=[["2026-07-01", 6000, 4950], ["2026-08-01", 7000, 5225]],
                         settings="X: Month · Y: Revenue")
            if w["type"] == "table":
                x.update(headers=["A"], rows=[[1], [2]])
            if w["type"] == "text":
                x.update(text="• Revenue is $23,175.\n• EU is 56.1% of revenue.")
            widgets.append(x)
    ds = spec["datasets"][0]
    rows = [list(r) for r in ds["rows"]]
    rows[0][1] = "=HYPERLINK(\"http://evil\")"   # text from an attachment must stay text
    body = {
        "target": target, "version": d["version"], "summary": spec["summary"],
        "parameters": [{"id": p["id"], "label": p["label"], "value": p["value"], "text": str(p["value"]),
                        "kind": p["kind"], "unit": p["unit"], "percent": p["control"] == "percent",
                        "min": p["min"], "max": p["max"], "rationale": p["rationale"]} for p in spec["parameters"]],
        "metrics": [{"id": m["id"], "label": m["label"], "value": 0.25 if m["format"] == "percent" else 23175,
                     "text": "x", "format": m["format"], "unit": m["unit"], "decimals": m["decimals"],
                     "formula": m["formula"], "description": m["description"]} for m in spec["metrics"]],
        "sections": [{"title": s["title"], "description": s["description"]} for s in spec["sections"]],
        "widgets": widgets,
        "datasets": [{"id": ds["id"], "label": ds["label"], "source": ds["source"],
                      "columns": [{k: c[k] for k in ("id", "label", "type", "unit", "formula", "editable")}
                                  for c in ds["columns"]], "rows": rows}],
        "sources": spec["sources"], "warnings": spec["warnings"],
    }
    body.update(over)
    return body


def test_download_has_every_part(client):
    d = _dashboard(client)
    r = client.post(f"/api/dashboards/{d['id']}/export", json=_body(d))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml")
    name = unquote(r.headers["content-disposition"].split("filename*=UTF-8''")[1])
    assert name.endswith(".xlsx") and d["title"][:20] in name

    wb = load_workbook(io.BytesIO(r.content))
    names = wb.sheetnames
    assert names[:4] == ["Contents", "KPIs", "Assumptions", "Narrative"] and names[-1] == "Columns"
    assert any(n.startswith("Chart - ") for n in names) and any(n.startswith("Data - ") for n in names)

    contents = wb["Contents"]
    assert contents["A1"].value == d["title"]
    links = [c.hyperlink.location for row in contents.iter_rows() for c in row if c.hyperlink]
    assert any("KPIs" in (link or "") for link in links)

    kpis = wb["KPIs"]
    assert [c.value for c in kpis[1]][:3] == ["Metric", "Value", "As shown"]
    fmts = {kpis.cell(row=i, column=8).value: kpis.cell(row=i, column=2).number_format for i in range(2, kpis.max_row + 1)}
    assert any(f.endswith("%") for f in fmts.values())

    chart_ws = wb[next(n for n in names if n.startswith("Chart - "))]
    assert len(chart_ws._charts) == 1

    data_ws = wb[next(n for n in names if n.startswith("Data - "))]
    assert data_ws.tables, "dataset is an Excel table"
    cells = [c for row in data_ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert cells and all(c.data_type == "s" for c in cells)

    assert "56.1%" in wb["Narrative"]["C2"].value


def test_export_rejects_an_outdated_version(client):
    d = _dashboard(client)
    r = client.post(f"/api/dashboards/{d['id']}/export", json=_body(d, version=d["version"] - 1))
    assert r.status_code == 409


def test_onedrive_target(client, monkeypatch, tmp_path):
    d = _dashboard(client)
    monkeypatch.setattr(db, "ONEDRIVE_DIR", None)
    r = client.post(f"/api/dashboards/{d['id']}/export", json=_body(d, "onedrive"))
    assert r.status_code == 409 and "OneDrive" in r.json()["detail"]

    monkeypatch.setattr(db, "ONEDRIVE_DIR", tmp_path / "ReportDashboard")
    first = client.post(f"/api/dashboards/{d['id']}/export", json=_body(d, "onedrive")).json()
    second = client.post(f"/api/dashboards/{d['id']}/export", json=_body(d, "onedrive")).json()
    files = sorted(p.name for p in (tmp_path / "ReportDashboard" / "exports").iterdir())
    assert len(files) == 2 and first["filename"] != second["filename"]   # never overwrites
    assert not any(f.endswith(".partial") for f in files)
    load_workbook(first["saved_to"])
