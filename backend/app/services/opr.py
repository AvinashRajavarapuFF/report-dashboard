"""Platts Oilgram Price Report (OPR) dashboards: one per issue, shown with the OPR trader-dashboard template.

Source of truth for content: the OPR-dashboards build folder (Dashboards/OPR-dashboards/_build): manifest.json lists
each issue with its text_<date>.json (articles, charts, glossary), prices_<date>.json (price tables) and
cur_<date>.json (curated KPIs, spreads, charts, lead, watch-list). `import_folder` copies them into the oprs table
(so they sync to OneDrive with the rest of the app) and the PDF into UPLOADS_DIR/opr/.

`render` fills app/opr_template.html (a copy of the build template) exactly as build.ps1 does, with links pointed at the
app: All OPRs -> app home, PDF -> /api/oprs/<date>/pdf, plus an Export to Excel button when shown inside the app.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

from app import db

TEMPLATE = Path(__file__).resolve().parent.parent / "opr_template.html"
PORTAL = "https://qh-apps.corp.hertshtengroup.com/live-dashboard/energy/platts"
# OPR sections never shown (same list as the template); prices are a data source only, with no Price tables section.
EXCLUDED_SECTIONS = {"gas liquids", "marine fuel", "resid", "feedstocks"}
SOURCE_DIR = Path(os.environ.get("REPORT_OPR_SOURCE") or Path(__file__).resolve().parents[4] / "OPR-dashboards")

_ALL_OPRS = '<a class="btn" href="index.html">All OPRs</a>'
_EXPORT_SNIPPET = """<script>
(function(){
  if (window.parent === window) return;
  var a = document.querySelector('#h-links a[href="/"]');
  var b = document.createElement('button');
  b.className = 'btn'; b.textContent = 'Export to Excel';
  b.onclick = function(){ parent.postMessage({type: 'opr-export'}, location.origin); };
  document.getElementById('h-links').insertBefore(b, a);
})();
</script>
</body>"""


class OprError(Exception):
    pass


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def import_folder(source: Path = SOURCE_DIR, conn: sqlite3.Connection | None = None) -> list[str]:
    """Upsert every issue listed in <source>/_build/manifest.json. Returns the dates imported."""
    build = source / "_build"
    manifest = _read_json(build / "manifest.json")
    own = conn is None
    conn = conn or db.connect()
    done: list[str] = []
    try:
        for m in manifest["oprs"]:
            bundle = {
                "text": _read_json(build / m["text"]),
                "data": _read_json(build / m["data"]),
                "cur": _read_json(build / m["cur"]),
                "portal": manifest.get("portal") or PORTAL,
            }
            pdf_rel = None
            pdf = source / m["pdf"] if m.get("pdf") else None
            if pdf and pdf.exists():
                dst = db.UPLOADS_DIR / "opr" / f"OPR_{m['date']}.pdf"
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.exists() or dst.stat().st_size != pdf.stat().st_size:
                    shutil.copyfile(pdf, dst)
                pdf_rel = f"opr/{dst.name}"
            conn.execute(
                f"INSERT INTO oprs(date, date_label, volume, issue, bundle, pdf_path) VALUES (?,?,?,?,?,?) "
                f"ON CONFLICT(date) DO UPDATE SET date_label=excluded.date_label, volume=excluded.volume, "
                f"issue=excluded.issue, bundle=excluded.bundle, pdf_path=excluded.pdf_path, updated_at={db.NOW}",
                (m["date"], m["dateLabel"], m["volume"], m["issue"],
                 json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), pdf_rel),
            )
            done.append(m["date"])
    finally:
        if own:
            conn.close()
    return done


def _signature(source: Path) -> str | None:
    build = source / "_build"
    if not (build / "manifest.json").exists():
        return None
    files = [build / "manifest.json", *build.glob("cur_*.json"), *(build / "data").glob("*.json"), *(source / "pdf").glob("*.pdf")]
    return "|".join(f"{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in sorted(files))


def sync_from_source(source: Path = SOURCE_DIR) -> list[str]:
    """Startup: re-import when the OPR build folder changed since the last import. Returns the dates imported."""
    sig = _signature(source)
    if sig is None:
        return []
    conn = db.connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='opr_source_sig'").fetchone()
        if row and row["value"] == sig:
            return []
        conn.execute("BEGIN IMMEDIATE")
        try:
            done = import_folder(source, conn)
            conn.execute("INSERT INTO settings(key, value) VALUES ('opr_source_sig', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (sig,))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return done
    finally:
        conn.close()


def list_oprs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT date, date_label, volume, issue, json_extract(bundle, '$.cur.indexLead') AS lead, updated_at "
        "FROM oprs ORDER BY date DESC"
    ).fetchall()
    return [{"date": r["date"], "date_label": r["date_label"], "volume": r["volume"], "issue": r["issue"],
             "index_lead": json.loads(r["lead"]) if r["lead"] else [], "updated_at": r["updated_at"]} for r in rows]


def _arr(v) -> list:
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and isinstance(v.get("value"), list):
        return v["value"]
    return []


def get(conn: sqlite3.Connection, date: str) -> dict:
    row = conn.execute("SELECT * FROM oprs WHERE date=?", (date,)).fetchone()
    if row is None:
        raise OprError("not found")
    bundle = json.loads(row["bundle"])
    # Same normalisation as the template: some files store lists as {"value": [...]} (PowerShell JSON).
    for k in ("glossary_terms", "charts", "articles"):
        bundle["text"][k] = _arr(bundle["text"].get(k))
    bundle["text"]["articles"] = [a for a in bundle["text"]["articles"]
                                  if str(a.get("section") or "").strip().lower() not in EXCLUDED_SECTIONS]
    bundle["data"]["glossary_terms"] = _arr(bundle["data"].get("glossary_terms"))
    bundle["data"]["tables"] = [dict(t, rows=_arr(t.get("rows"))) for t in _arr(bundle["data"].get("tables"))]
    return {
        "meta": {"date": row["date"], "dateLabel": row["date_label"], "volume": row["volume"], "issue": row["issue"],
                 "portal": bundle.get("portal") or PORTAL,
                 "pdf": f"/api/oprs/{row['date']}/pdf" if row["pdf_path"] else None},
        "text": bundle["text"], "data": bundle["data"], "cur": bundle["cur"],
        "pdf_path": row["pdf_path"],
    }


def render(opr: dict) -> str:
    """The OPR dashboard page, as build.ps1 makes it, with app links."""
    template = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps({k: opr[k] for k in ("meta", "text", "data", "cur")}, ensure_ascii=False,
                         separators=(",", ":")).replace("</", "<\\/")
    title = f"OPR {opr['meta']['dateLabel']} | Trader dashboard"
    if _ALL_OPRS not in template or "</script>\n</body>" not in template:
        raise OprError("the OPR template changed; update services/opr.py")
    page = template.replace("__TITLE__", html.escape(title))
    page = page.replace(_ALL_OPRS, '<a class="btn" href="/" target="_top">All OPRs</a>')
    page = page.replace("</script>\n</body>", "</script>\n" + _EXPORT_SNIPPET, 1)
    return page.replace("__DATA__", payload, 1)


# ---------------------------------------------------------------- the template's lookups, in Python

def tables(opr: dict) -> list[dict]:
    return _arr(opr["data"].get("tables"))


def find_row(opr: dict, ref: dict | None) -> dict | None:
    """Same rule as findRow() in the template."""
    if not ref:
        return None
    ts = tables(opr)
    t = next((t for t in ts if t["name"] == ref.get("t") and ("p" not in ref or t.get("page") == ref["p"])), None) \
        or next((t for t in ts if t["name"] == ref.get("t")), None)
    if not t:
        return None
    r = next((r for r in t.get("rows") or [] if r.get("name") == ref.get("r")), None)
    if not r:
        return None
    v = r.get("value")
    if v is None and r.get("low") is not None and r.get("high") is not None:
        v = (r["low"] + r["high"]) / 2
    return {"table": t, "row": r, "value": v, "change": r.get("change"), "page": t.get("page"),
            "unit": r.get("unit") or t.get("unit")}


def calc_spread(opr: dict, sp: dict) -> dict | None:
    """Same rule as calcSpread() in the template."""
    v, c, ok_c, parts = 0.0, 0.0, True, []
    for leg in sp["legs"]:
        f = find_row(opr, leg["ref"])
        if not f or f["value"] is None:
            return None
        m = (leg.get("mult") or 1) * (leg.get("sign") or 1)
        v += f["value"] * m
        if f["change"] is None:
            ok_c = False
        else:
            c += f["change"] * m
        mult = f" ×{leg['mult']}" if leg.get("mult") not in (None, 1) else ""
        parts.append(f"{'− ' if (leg.get('sign') or 1) < 0 else '+ '}{leg.get('short') or f['row']['name']} "
                     f"{f['value']}{mult} (p.{f['page']})")
    if sp.get("div"):
        v, c = v / sp["div"], c / sp["div"]
    return {"v": v, "c": round(c, 4) if ok_c else None, "parts": parts}


_TAG = re.compile(r"<[^>]+>")


def plain(s: str | None) -> str:
    return html.unescape(_TAG.sub("", s or ""))
