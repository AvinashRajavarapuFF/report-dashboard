"""Formula grammar (parse only). Mirror of frontend/src/lib/formula.ts.

Precedence low -> high: or, and, not, comparison, + -, * / %, ^ (right assoc), unary -, call/primary.
Shared fixtures: ../shared/formula-cases.json (run by pytest and Vitest).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
   |(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
   |(?P<str>"(?:[^"\\]|\\.)*")
   |(?P<metric>@[a-z][a-z0-9_]*)
   |(?P<param>\$[a-z][a-z0-9_]*)
   |(?P<ident>[A-Za-z_][A-Za-z0-9_]*)
   |(?P<op>==|!=|<=|>=|[-+*/%^<>(),.])
    """,
    re.X,
)

SCALAR_FNS: dict[str, tuple[int, int | None]] = {
    "if": (3, 3),
    "round": (1, 2),
    "abs": (1, 1),
    "least": (1, None),
    "greatest": (1, None),
    "safe_div": (2, 2),
    "pct_change": (2, 2),
    "coalesce": (1, None),
}
# aggregate -> (min args, max args); first arg is ds.col (count: ds)
AGG_FNS: dict[str, tuple[int, int]] = {
    "sum": (1, 2), "avg": (1, 2), "min": (1, 2), "max": (1, 2), "median": (1, 2),
    "count": (1, 2), "distinct": (1, 1), "first": (1, 1), "last": (1, 1),
}
KEYWORDS = {"and", "or", "not", "true", "false", "null"}

_BIN_BP = {
    "or": 1, "and": 2,
    "==": 4, "!=": 4, "<": 4, "<=": 4, ">": 4, ">=": 4,
    "+": 5, "-": 5, "*": 6, "/": 6, "%": 6, "^": 7,
}
_NOT_BP = 3
_UNARY_MINUS_BP = 8


class FormulaError(Exception):
    pass


@dataclass
class Tok:
    kind: str  # num str metric param ident op eof
    value: str
    pos: int


def tokenize(src: str) -> list[Tok]:
    out: list[Tok] = []
    i = 0
    while i < len(src):
        m = _TOKEN_RE.match(src, i)
        if not m:
            raise FormulaError(f"unexpected character {src[i]!r} at {i}")
        kind = m.lastgroup or ""
        if kind != "ws":
            out.append(Tok(kind, m.group(), i))
        i = m.end()
    out.append(Tok("eof", "", len(src)))
    return out


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s[1:-1])


class _Parser:
    def __init__(self, src: str):
        self.toks = tokenize(src)
        self.i = 0

    def peek(self) -> Tok:
        return self.toks[self.i]

    def next(self) -> Tok:
        t = self.toks[self.i]
        self.i += 1
        return t

    def expect(self, value: str) -> None:
        t = self.next()
        if t.value != value:
            raise FormulaError(f"expected {value!r} at {t.pos}, got {t.value or 'end'!r}")

    def binop(self) -> str | None:
        t = self.peek()
        if t.kind == "op" and t.value in _BIN_BP:
            return t.value
        if t.kind == "ident" and t.value in ("and", "or"):
            return t.value
        return None

    def expr(self, min_bp: int = 0) -> dict[str, Any]:
        left = self.prefix()
        while True:
            op = self.binop()
            if op is None:
                break
            bp = _BIN_BP[op]
            if bp <= min_bp:
                break
            self.next()
            right = self.expr(bp - 1 if op == "^" else bp)
            left = {"k": "bin", "op": op, "a": left, "b": right}
        return left

    def prefix(self) -> dict[str, Any]:
        t = self.next()
        if t.kind == "num":
            return {"k": "num", "v": float(t.value)}
        if t.kind == "str":
            return {"k": "str", "v": _unescape(t.value)}
        if t.kind == "metric":
            return {"k": "metric", "id": t.value[1:]}
        if t.kind == "param":
            return {"k": "param", "id": t.value[1:]}
        if t.kind == "op" and t.value == "-":
            return {"k": "un", "op": "-", "a": self.expr(_UNARY_MINUS_BP)}
        if t.kind == "op" and t.value == "(":
            e = self.expr(0)
            self.expect(")")
            return e
        if t.kind == "ident":
            name = t.value
            if name == "not":
                return {"k": "un", "op": "not", "a": self.expr(_NOT_BP)}
            if name in ("true", "false"):
                return {"k": "bool", "v": name == "true"}
            if name == "null":
                return {"k": "null"}
            if name in ("and", "or"):
                raise FormulaError(f"unexpected {name!r} at {t.pos}")
            if not ID_RE.match(name):
                raise FormulaError(f"invalid identifier {name!r} (use lowercase snake_case)")
            nxt = self.peek()
            if nxt.kind == "op" and nxt.value == "(":
                self.next()
                args: list[dict[str, Any]] = []
                if not (self.peek().kind == "op" and self.peek().value == ")"):
                    while True:
                        args.append(self.expr(0))
                        if self.peek().kind == "op" and self.peek().value == ",":
                            self.next()
                            continue
                        break
                self.expect(")")
                return {"k": "call", "fn": name, "args": args}
            if nxt.kind == "op" and nxt.value == ".":
                self.next()
                col = self.next()
                if col.kind != "ident" or not ID_RE.match(col.value):
                    raise FormulaError(f"expected column id after '{name}.' at {col.pos}")
                return {"k": "ref", "ds": name, "col": col.value}
            return {"k": "col", "name": name}
        raise FormulaError(f"unexpected {t.value or 'end of formula'!r} at {t.pos}")


def parse(src: str) -> dict[str, Any]:
    if not src or not src.strip():
        raise FormulaError("empty formula")
    p = _Parser(src)
    ast = p.expr(0)
    if p.peek().kind != "eof":
        t = p.peek()
        raise FormulaError(f"unexpected {t.value!r} at {t.pos}")
    return ast


# ---------------------------------------------------------------- reference checks

@dataclass
class Deps:
    metrics: set[str]
    params: set[str]
    columns: set[tuple[str, str]]  # (dataset, column)


class Catalog:
    """What ids exist in a spec, for scope checks."""

    def __init__(self, datasets: dict[str, set[str]], params: set[str], metrics: set[str]):
        self.datasets = datasets
        self.params = params
        self.metrics = metrics


def _check_args(fn: str, n: int, bounds: tuple[int, int | None]) -> None:
    lo, hi = bounds
    if n < lo or (hi is not None and n > hi):
        want = f"{lo}" if lo == hi else f"{lo}+" if hi is None else f"{lo}-{hi}"
        raise FormulaError(f"{fn}() takes {want} argument(s), got {n}")


def check_row(ast: dict[str, Any], ds: str, cat: Catalog, deps: Deps) -> None:
    """Row scope: bare identifiers are columns of `ds`; $params allowed; no metrics/aggregates."""
    k = ast["k"]
    if k == "col":
        if ast["name"] not in cat.datasets.get(ds, set()):
            raise FormulaError(f"unknown column {ast['name']} in dataset {ds}")
        deps.columns.add((ds, ast["name"]))
    elif k == "param":
        if ast["id"] not in cat.params:
            raise FormulaError(f"unknown parameter ${ast['id']}")
        deps.params.add(ast["id"])
    elif k == "metric":
        raise FormulaError(f"@{ast['id']}: metrics are not allowed in row formulas")
    elif k == "ref":
        raise FormulaError(f"{ast['ds']}.{ast['col']}: use a bare column id in row formulas")
    elif k == "un":
        check_row(ast["a"], ds, cat, deps)
    elif k == "bin":
        check_row(ast["a"], ds, cat, deps)
        check_row(ast["b"], ds, cat, deps)
    elif k == "call":
        fn = ast["fn"]
        if fn in AGG_FNS:
            raise FormulaError(f"{fn}() is an aggregate; not allowed in row formulas")
        if fn not in SCALAR_FNS:
            raise FormulaError(f"unknown function {fn}()")
        _check_args(fn, len(ast["args"]), SCALAR_FNS[fn])
        for a in ast["args"]:
            check_row(a, ds, cat, deps)


def check_metric(ast: dict[str, Any], cat: Catalog, deps: Deps) -> None:
    """Metric scope: aggregates over datasets, @metrics, $params, scalar functions."""
    k = ast["k"]
    if k == "col":
        raise FormulaError(f"bare identifier {ast['name']} outside an aggregate (use ds.column inside sum/avg/...)")
    if k == "ref":
        raise FormulaError(f"{ast['ds']}.{ast['col']} must be inside an aggregate such as sum()")
    if k == "metric":
        if ast["id"] not in cat.metrics:
            raise FormulaError(f"unknown metric @{ast['id']}")
        deps.metrics.add(ast["id"])
    elif k == "param":
        if ast["id"] not in cat.params:
            raise FormulaError(f"unknown parameter ${ast['id']}")
        deps.params.add(ast["id"])
    elif k == "un":
        check_metric(ast["a"], cat, deps)
    elif k == "bin":
        check_metric(ast["a"], cat, deps)
        check_metric(ast["b"], cat, deps)
    elif k == "call":
        fn, args = ast["fn"], ast["args"]
        if fn in AGG_FNS:
            _check_args(fn, len(args), AGG_FNS[fn])
            target = args[0]
            if fn == "count":
                if target["k"] != "col":
                    raise FormulaError("count() takes a dataset id as first argument, e.g. count(orders)")
                ds = target["name"]
                if ds not in cat.datasets:
                    raise FormulaError(f"unknown dataset {ds}")
            else:
                if target["k"] != "ref":
                    raise FormulaError(f"{fn}() takes dataset.column as first argument")
                ds, col = target["ds"], target["col"]
                if ds not in cat.datasets:
                    raise FormulaError(f"unknown dataset {ds}")
                if col not in cat.datasets[ds]:
                    raise FormulaError(f"unknown column {ds}.{col}")
                deps.columns.add((ds, col))
            if len(args) == 2:
                check_row(args[1], ds, cat, deps)
        elif fn in SCALAR_FNS:
            _check_args(fn, len(args), SCALAR_FNS[fn])
            for a in args:
                check_metric(a, cat, deps)
        else:
            raise FormulaError(f"unknown function {fn}()")
