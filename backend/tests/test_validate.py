import copy
import json
import time

import pytest

from app.models import ReportSpec
from app.services.formula import Catalog, Deps, FormulaError, check_metric, check_row, parse
from app.services.validate import parse_spec, validate_spec

from .conftest import SHARED

CASES = json.loads((SHARED / "formula-cases.json").read_text(encoding="utf-8"))
CTX = CASES["context"]
CAT = Catalog(
    {ds: set(v["columns"]) for ds, v in CTX["datasets"].items()},
    set(CTX["params"]),
    set(CTX["metrics"]),
)


@pytest.mark.parametrize("case", CASES["metric"], ids=lambda c: c["f"] or "<empty>")
def test_metric_cases(case):
    if case["ok"]:
        check_metric(parse(case["f"]), CAT, Deps(set(), set(), set()))
    else:
        with pytest.raises(FormulaError) as e:
            check_metric(parse(case["f"]), CAT, Deps(set(), set(), set()))
        assert case["error"] in str(e.value)


@pytest.mark.parametrize("case", CASES["row"], ids=lambda c: c["f"])
def test_row_cases(case):
    if case["ok"]:
        check_row(parse(case["f"]), "sales", CAT, Deps(set(), set(), set()))
    else:
        with pytest.raises(FormulaError) as e:
            check_row(parse(case["f"]), "sales", CAT, Deps(set(), set(), set()))
        assert case["error"] in str(e.value)


def test_precedence_shape():
    ast = parse("not a == b and c")
    assert ast["op"] == "and"
    assert ast["a"] == {"k": "un", "op": "not", "a": {"k": "bin", "op": "==", "a": {"k": "col", "name": "a"},
                                                      "b": {"k": "col", "name": "b"}}}


def test_sample_specs_valid(sample_spec, seed_spec):
    for raw in (sample_spec, seed_spec):
        spec, errors = parse_spec(raw)
        assert spec is not None
        assert errors == []


def _errors(raw):
    spec, errors = parse_spec(raw)
    return errors


def test_unknown_column_and_placeholder(sample_spec):
    raw = copy.deepcopy(sample_spec)
    raw["metrics"][0]["formula"] = "sum(sales.revnue)"
    raw["sections"][0]["widgets"][2]["markdown"] += " {{@nope}}"
    errs = _errors(raw)
    assert {"path": "metrics[0].formula", "message": "unknown column sales.revnue"} in errs
    assert any(e["message"] == "unknown placeholder @nope" for e in errs)


def test_cycle_detected(sample_spec):
    raw = copy.deepcopy(sample_spec)
    raw["metrics"][0]["formula"] = "@vs_target + 1"
    errs = _errors(raw)
    assert any("dependency cycle" in e["message"] for e in errs)


def test_row_cycle_detected(sample_spec):
    raw = copy.deepcopy(sample_spec)
    cols = raw["datasets"][0]["columns"]
    cols.append({"id": "a", "label": "A", "type": "number", "unit": None, "formula": "revenue + 1", "editable": False})
    cols[4]["formula"] = "a * 2"
    for r in raw["datasets"][0]["rows"]:
        r.append(None)
    assert any("dependency cycle" in e["message"] for e in _errors(raw))


def test_shape_and_widget_errors(sample_spec):
    raw = copy.deepcopy(sample_spec)
    raw["datasets"][0]["rows"][0] = ["2026-07-01", "EU", "lots", 50, None]
    raw["datasets"][0]["rows"][1] = ["2026-13-01", "US", 90, 55, None]
    raw["datasets"][0]["rows"][2] = ["2026-08-01", "EU", 140]
    raw["sections"][0]["widgets"][0]["span"] = 5
    raw["sections"][0]["widgets"][1]["y"] = ["profit"]
    raw["sections"][0]["widgets"][1]["filter"] = "zone == \"EU\""
    raw["parameters"][0]["max"] = 100
    paths = {e["path"] for e in _errors(raw)}
    assert {"datasets[0].rows[0][2]", "datasets[0].rows[1][0]", "datasets[0].rows[2]",
            "sections[0].widgets[0].span", "sections[0].widgets[1].y", "sections[0].widgets[1].filter",
            "parameters[0].value"} <= paths


def test_extra_field_rejected(sample_spec):
    raw = copy.deepcopy(sample_spec)
    raw["metrics"][0]["color"] = "red"
    spec, errs = parse_spec(raw)
    assert spec is None and errs[0]["path"] == "metrics[0].color"


def test_duplicate_ids(sample_spec):
    raw = copy.deepcopy(sample_spec)
    raw["metrics"][1]["id"] = "total_revenue"
    assert any("duplicate metric id" in e["message"] for e in _errors(raw))


def test_validation_speed_10k_rows(seed_spec):
    raw = copy.deepcopy(seed_spec)
    base = raw["datasets"][0]["rows"]
    raw["datasets"][0]["rows"] = [list(base[i % len(base)]) for i in range(10_000)]
    spec = ReportSpec.model_validate(raw)
    t = time.perf_counter()
    assert validate_spec(spec) == []
    elapsed = (time.perf_counter() - t) * 1000
    assert elapsed < 50, f"validate_spec took {elapsed:.1f} ms"
