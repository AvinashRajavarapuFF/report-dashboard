import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="report-dash-test-")
os.environ["REPORT_DATA_DIR"] = _TMP
os.environ["REPORT_OPR_SOURCE"] = os.path.join(_TMP, "no-opr-source")   # tests import OPRs explicitly
os.environ.pop("ANTHROPIC_API_KEY", None)

ROOT = Path(__file__).resolve().parents[2]
SHARED = ROOT / "shared"


@pytest.fixture(scope="session", autouse=True)
def _cleanup():
    yield
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture
def sample_spec() -> dict:
    return json.loads((SHARED / "sample-spec.json").read_text(encoding="utf-8"))


@pytest.fixture
def seed_spec() -> dict:
    return json.loads((ROOT / "backend" / "app" / "sample_spec.json").read_text(encoding="utf-8"))
