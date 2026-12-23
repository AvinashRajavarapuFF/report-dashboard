"""Shared code for the OPR tools in ../ (fetch, prices, pdf_text, check, make_cur, finish, open_app).

Run every tool with the backend's Python (backend/.venv), which has pypdf. Paths come from the app
(backend/app/opr_paths.py), so the tools write exactly where the app reads.
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "backend") not in sys.path:
    sys.path.insert(0, str(REPO / "backend"))
