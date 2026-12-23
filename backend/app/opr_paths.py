"""Where the Platts OPR files are kept. One rule, shared by the app (services/opr.py) and the tools in ../opr/.

The OPR folder holds the licensed files for every issue (never in git):
    pdf/OPR_<date>.pdf
    _build/manifest.json                    issues to show (date, volume, issue, file names)
    _build/data/prices_<date>.json          printed price tables
    _build/data/text_<date>.json            articles, charts, glossary
    _build/curtext_<date>.json              headline lines and watch-list
    _build/diff_<date>.json                 crude differentials
    _build/cur_<date>.json                  dashboard settings (tiles, spreads, curves, plus the two files above)

First match wins:
1. REPORT_OPR_SOURCE, if set.
2. OPR-dashboards next to this repo, if that folder exists (the original setup).
3. <OneDrive>/ReportDashboard/OPR when OneDrive is on (same rule as the database snapshot, see db.py).
4. <local data folder>/OPR, i.e. %LOCALAPPDATA%/ReportDashboard/OPR.
"""
from __future__ import annotations

import os
from pathlib import Path

from app import db

REPO = Path(__file__).resolve().parents[2]


def opr_folder() -> Path:
    custom = os.environ.get("REPORT_OPR_SOURCE", "").strip()
    if custom:
        return Path(custom)
    sibling = REPO.parent / "OPR-dashboards"
    if (sibling / "_build").is_dir():
        return sibling
    return (db.ONEDRIVE_DIR or db.DATA_DIR) / "OPR"


def cache_folder() -> Path:
    """Parsed PDF text, re-made on demand. On local disk (not synced): it is a cache of licensed content."""
    return db.DATA_DIR / "opr-cache"
