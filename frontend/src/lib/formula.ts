// Formula language: tokenizer -> Pratt parser -> AST -> compiled closures. Never eval().
// Mirror of backend/app/services/formula.py; shared fixtures in shared/formula-cases.json.
//
// Precedence low -> high: or, and, not, comparison, + -, * / %, ^ (right assoc), unary -, call/primary.

export type Scalar = number | string | boolean | null;
export interface Err {
  error: string;
}
export type Value = Scalar | Err;

export const isErr = (v: unknown): v is Err => typeof v === "object" && v !== null && "error" in v;

export type Node =
  | { k: "num"; v: number }
  | { k: "str"; v: string }
  | { k: "bool"; v: boolean }
  | { k: "null" }
  | { k: "col"; name: string }
  | { k: "ref"; ds: string; col: string }
  | { k: "metric"; id: string }
  | { k: "param"; id: string }
  | { k: "un"; op: "-" | "not"; a: Node }
  | { k: "bin"; op: string; a: Node; b: Node }
  | { k: "call"; fn: string; args: Node[] };

export class FormulaError extends Error {}

export const ID_RE = /^[a-z][a-z0-9_]*$/;

const SCALAR_FNS: Record<string, [number, number | null]> = {
  if: [3, 3],
  round: [1, 2],
  abs: [1, 1],
  least: [1, null],
  greatest: [1, null],
  safe_div: [2, 2],
  pct_change: [2, 2],
  coalesce: [1, null],
};
const AGG_FNS: Record<string, [number, number]> = {
  sum: [1, 2], avg: [1, 2], min: [1, 2], max: [1, 2], median: [1, 2],
  count: [1, 2], distinct: [1, 1], first: [1, 1], last: [1, 1],
};
export const FUNCTION_NAMES = [...Object.keys(SCALAR_FNS), ...Object.keys(AGG_FNS)];

const BIN_BP: Record<string, number> = {
  or: 1, and: 2,
  "==": 4, "!=": 4, "<": 4, "<=": 4, ">": 4, ">=": 4,
  "+": 5, "-": 5, "*": 6, "/": 6, "%": 6, "^": 7,
};
const NOT_BP = 3;
const UNARY_MINUS_BP = 8;

interface Tok {
  kind: "num" | "str" | "metric" | "param" | "ident" | "op" | "eof";
  value: string;
  pos: number;
}

const TOKEN_RE =
  /(\s+)|((?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|("(?:[^"\\]|\\.)*")|(@[a-z][a-z0-9_]*)|(\$[a-z][a-z0-9_]*)|([A-Za-z_][A-Za-z0-9_]*)|(==|!=|<=|>=|[-+*/%^<>(),.])/y;
const KINDS: Tok["kind"][] = ["num", "str", "metric", "param", "ident", "op"];

export function tokenize(src: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < src.length) {
    TOKEN_RE.lastIndex = i;
    const m = TOKEN_RE.exec(src);
    if (!m) throw new FormulaError(`unexpected character '${src[i]}' at ${i}`);
    if (m[1] === undefined) {
      const g = m.slice(2).findIndex((x) => x !== undefined);
      out.push({ kind: KINDS[g], value: m[0], pos: i });
    }
    i = TOKEN_RE.lastIndex;
  }
  out.push({ kind: "eof", value: "", pos: src.length });
  return out;
}

class Parser {
  private toks: Tok[];
  private i = 0;
  constructor(src: string) {
    this.toks = tokenize(src);
  }
  peek(): Tok {
    return this.toks[this.i];
  }
  next(): Tok {
    return this.toks[this.i++];
  }
  isOp(v: string): boolean {
    const t = this.peek();
    return t.kind === "op" && t.value === v;
  }
  expect(v: string): void {
    const t = this.next();
    if (t.value !== v) throw new FormulaError(`expected '${v}' at ${t.pos}, got '${t.value || "end"}'`);
  }
  binop(): string | null {
    const t = this.peek();
    if (t.kind === "op" && t.value in BIN_BP) return t.value;
    if (t.kind === "ident" && (t.value === "and" || t.value === "or")) return t.value;
    return null;
  }
  expr(minBp = 0): Node {
    let left = this.prefix();
    for (;;) {
      const op = this.binop();
      if (op === null) break;
      const bp = BIN_BP[op];
      if (bp <= minBp) break;
      this.next();
      const right = this.expr(op === "^" ? bp - 1 : bp);
      left = { k: "bin", op, a: left, b: right };
    }
    return left;
  }
  prefix(): Node {
    const t = this.next();
    switch (t.kind) {
      case "num":
        return { k: "num", v: Number(t.value) };
      case "str":
        return { k: "str", v: t.value.slice(1, -1).replace(/\\(.)/g, "$1") };
      case "metric":
        return { k: "metric", id: t.value.slice(1) };
      case "param":
        return { k: "param", id: t.value.slice(1) };
      case "op":
        if (t.value === "-") return { k: "un", op: "-", a: this.expr(UNARY_MINUS_BP) };
        if (t.value === "(") {
          const e = this.expr(0);
          this.expect(")");
          return e;
        }
        break;
      case "ident": {
        const name = t.value;
        if (name === "not") return { k: "un", op: "not", a: this.expr(NOT_BP) };
        if (name === "true" || name === "false") return { k: "bool", v: name === "true" };
        if (name === "null") return { k: "null" };
        if (name === "and" || name === "or") throw new FormulaError(`unexpected '${name}' at ${t.pos}`);
        if (!ID_RE.test(name)) throw new FormulaError(`invalid identifier '${name}' (use lowercase snake_case)`);
        if (this.isOp("(")) {
          this.next();
          const args: Node[] = [];
          if (!this.isOp(")")) {
            for (;;) {
              args.push(this.expr(0));
              if (this.isOp(",")) {
                this.next();
                continue;
              }
              break;
            }
          }
          this.expect(")");
          return { k: "call", fn: name, args };
        }
        if (this.isOp(".")) {
          this.next();
          const col = this.next();
          if (col.kind !== "ident" || !ID_RE.test(col.value))
            throw new FormulaError(`expected column id after '${name}.' at ${col.pos}`);
          return { k: "ref", ds: name, col: col.value };
        }
        return { k: "col", name };
      }
    }
    throw new FormulaError(`unexpected '${t.value || "end of formula"}' at ${t.pos}`);
  }
}

export function parse(src: string): Node {
  if (!src || !src.trim()) throw new FormulaError("empty formula");
  const p = new Parser(src);
  const ast = p.expr(0);
  const t = p.peek();
  if (t.kind !== "eof") throw new FormulaError(`unexpected '${t.value}' at ${t.pos}`);
  return ast;
}

// ------------------------------------------------------------------ compile

/** Columnar dataset as seen by compiled formulas. */
export interface DataCols {
  n: number;
  cols: Record<string, Scalar[]>;
}

export interface Env {
  data: Record<string, DataCols>;
  params: Record<string, number>;
  metrics: Record<string, Value>;
}

/** What ids exist, for scope checks at compile time. */
export interface Catalog {
  datasets: Record<string, Set<string>>;
  params: Set<string>;
  metrics: Set<string>;
}

export interface Deps {
  metrics: Set<string>;
  params: Set<string>;
  columns: Set<string>; // "ds.col"
}

export const emptyDeps = (): Deps => ({ metrics: new Set(), params: new Set(), columns: new Set() });

/** Compiled formula: row scope uses `i`; metric scope ignores it. */
export type Fn = (env: Env, i: number) => Value;

const truthy = (v: Scalar): boolean => v !== null && v !== false && v !== 0 && v !== "";

function checkArgs(fn: string, n: number, [lo, hi]: [number, number | null]): void {
  if (n < lo || (hi !== null && n > hi)) {
    const want = lo === hi ? `${lo}` : hi === null ? `${lo}+` : `${lo}-${hi}`;
    throw new FormulaError(`${fn}() takes ${want} argument(s), got ${n}`);
  }
}

function num(v: Scalar, what: string): number | Err {
  if (typeof v === "number") return v;
  return { error: `${what}: expected a number, got ${JSON.stringify(v)}` };
}

function arith(op: string, a: Value, b: Value): Value {
  if (isErr(a)) return a;
  if (isErr(b)) return b;
  if (a === null || b === null) return null;
  const x = num(a, op);
  if (isErr(x)) return x;
  const y = num(b, op);
  if (isErr(y)) return y;
  switch (op) {
    case "+": return x + y;
    case "-": return x - y;
    case "*": return x * y;
    case "/": return y === 0 ? null : x / y;
    case "%": return y === 0 ? null : x % y;
    case "^": {
      const r = Math.pow(x, y);
      return Number.isFinite(r) ? r : null;
    }
  }
  return { error: `unknown operator ${op}` };
}

function compare(op: string, a: Value, b: Value): Value {
  if (isErr(a)) return a;
  if (isErr(b)) return b;
  if (a === null || b === null) {
    if (op === "==") return a === b;
    if (op === "!=") return a !== b;
    return false;
  }
  switch (op) {
    case "==": return a === b;
    case "!=": return a !== b;
    case "<": return a < b;
    case "<=": return a <= b;
    case ">": return a > b;
    case ">=": return a >= b;
  }
  return { error: `unknown operator ${op}` };
}

function compileScalarCall(fn: string, args: Fn[]): Fn {
  switch (fn) {
    case "if": {
      const [c, a, b] = args;
      return (env, i) => {
        const cv = c(env, i);
        if (isErr(cv)) return cv;
        return truthy(cv) ? a(env, i) : b(env, i);
      };
    }
    case "round": {
      const [x, n] = args;
      return (env, i) => {
        const xv = x(env, i);
        const nv = n ? n(env, i) : 0;
        if (isErr(xv)) return xv;
        if (isErr(nv)) return nv;
        if (xv === null || nv === null) return null;
        if (typeof xv !== "number" || typeof nv !== "number") return { error: "round: expected numbers" };
        const d = Math.trunc(nv);
        if (d >= 0) {
          const f = 10 ** d;
          return Math.round((xv + Number.EPSILON * Math.sign(xv)) * f) / f;
        }
        const f = 10 ** -d;
        return Math.round(xv / f) * f;
      };
    }
    case "abs": {
      const [x] = args;
      return (env, i) => {
        const v = x(env, i);
        if (isErr(v) || v === null) return v;
        return typeof v === "number" ? Math.abs(v) : { error: "abs: expected a number" };
      };
    }
    case "least":
    case "greatest": {
      const pick = fn === "least" ? Math.min : Math.max;
      return (env, i) => {
        let best: number | null = null;
        for (const a of args) {
          const v = a(env, i);
          if (isErr(v)) return v;
          if (v === null) continue;
          if (typeof v !== "number") return { error: `${fn}: expected numbers` };
          best = best === null ? v : pick(best, v);
        }
        return best;
      };
    }
    case "safe_div": {
      const [a, b] = args;
      return (env, i) => {
        const av = a(env, i);
        const bv = b(env, i);
        if (isErr(av)) return av;
        if (isErr(bv)) return bv;
        if (av === null || bv === null || bv === 0) return null;
        return arith("/", av, bv);
      };
    }
    case "pct_change": {
      const [o, n] = args;
      return (env, i) => {
        const ov = o(env, i);
        const nv = n(env, i);
        if (isErr(ov)) return ov;
        if (isErr(nv)) return nv;
        if (ov === null || nv === null || ov === 0) return null;
        if (typeof ov !== "number" || typeof nv !== "number") return { error: "pct_change: expected numbers" };
        return (nv - ov) / ov;
      };
    }
    case "coalesce":
      return (env, i) => {
        for (const a of args) {
          const v = a(env, i);
          if (isErr(v)) return v;
          if (v !== null) return v;
        }
        return null;
      };
  }
  throw new FormulaError(`unknown function ${fn}()`);
}

export type Scope = { kind: "row"; ds: string } | { kind: "metric" };

function compileNode(node: Node, scope: Scope, cat: Catalog, deps: Deps): Fn {
  switch (node.k) {
    case "num":
    case "str":
    case "bool": {
      const v = node.v;
      return () => v;
    }
    case "null":
      return () => null;
    case "col": {
      if (scope.kind === "metric")
        throw new FormulaError(`bare identifier ${node.name} outside an aggregate (use ds.column inside sum/avg/...)`);
      const ds = scope.ds;
      if (!cat.datasets[ds]?.has(node.name)) throw new FormulaError(`unknown column ${node.name} in dataset ${ds}`);
      deps.columns.add(`${ds}.${node.name}`);
      const name = node.name;
      return (env, i) => {
        const v = env.data[ds].cols[name][i];
        return v === undefined ? null : v;
      };
    }
    case "ref":
      if (scope.kind === "row") throw new FormulaError(`${node.ds}.${node.col}: use a bare column id in row formulas`);
      throw new FormulaError(`${node.ds}.${node.col} must be inside an aggregate such as sum()`);
    case "metric": {
      if (scope.kind === "row") throw new FormulaError(`@${node.id}: metrics are not allowed in row formulas`);
      if (!cat.metrics.has(node.id)) throw new FormulaError(`unknown metric @${node.id}`);
      deps.metrics.add(node.id);
      const id = node.id;
      return (env) => {
        const v = env.metrics[id];
        return v === undefined ? { error: `@${id} not computed` } : v;
      };
    }
    case "param": {
      if (!cat.params.has(node.id)) throw new FormulaError(`unknown parameter $${node.id}`);
      deps.params.add(node.id);
      const id = node.id;
      return (env) => env.params[id] ?? null;
    }
    case "un": {
      const a = compileNode(node.a, scope, cat, deps);
      if (node.op === "not")
        return (env, i) => {
          const v = a(env, i);
          return isErr(v) ? v : !truthy(v);
        };
      return (env, i) => {
        const v = a(env, i);
        if (isErr(v) || v === null) return v;
        return typeof v === "number" ? -v : { error: "unary -: expected a number" };
      };
    }
    case "bin": {
      const a = compileNode(node.a, scope, cat, deps);
      const b = compileNode(node.b, scope, cat, deps);
      const op = node.op;
      if (op === "and")
        return (env, i) => {
          const x = a(env, i);
          if (isErr(x)) return x;
          if (!truthy(x)) return false;
          const y = b(env, i);
          return isErr(y) ? y : truthy(y);
        };
      if (op === "or")
        return (env, i) => {
          const x = a(env, i);
          if (isErr(x)) return x;
          if (truthy(x)) return true;
          const y = b(env, i);
          return isErr(y) ? y : truthy(y);
        };
      if (["==", "!=", "<", "<=", ">", ">="].includes(op)) return (env, i) => compare(op, a(env, i), b(env, i));
      return (env, i) => arith(op, a(env, i), b(env, i));
    }
    case "call": {
      const { fn, args } = node;
      if (fn in AGG_FNS) {
        if (scope.kind === "row") throw new FormulaError(`${fn}() is an aggregate; not allowed in row formulas`);
        checkArgs(fn, args.length, AGG_FNS[fn]);
        return compileAggregate(fn, args, cat, deps);
      }
      if (fn in SCALAR_FNS) {
        checkArgs(fn, args.length, SCALAR_FNS[fn]);
        return compileScalarCall(fn, args.map((a) => compileNode(a, scope, cat, deps)));
      }
      throw new FormulaError(`unknown function ${fn}()`);
    }
  }
}

function compileAggregate(fn: string, args: Node[], cat: Catalog, deps: Deps): Fn {
  const target = args[0];
  let ds: string;
  let col: string | null = null;
  if (fn === "count") {
    if (target.k !== "col") throw new FormulaError("count() takes a dataset id as first argument, e.g. count(orders)");
    ds = target.name;
    if (!(ds in cat.datasets)) throw new FormulaError(`unknown dataset ${ds}`);
  } else {
    if (target.k !== "ref") throw new FormulaError(`${fn}() takes dataset.column as first argument`);
    ds = target.ds;
    col = target.col;
    if (!(ds in cat.datasets)) throw new FormulaError(`unknown dataset ${ds}`);
    if (!cat.datasets[ds].has(col)) throw new FormulaError(`unknown column ${ds}.${col}`);
    deps.columns.add(`${ds}.${col}`);
  }
  const cond = args.length === 2 ? compileNode(args[1], { kind: "row", ds }, cat, deps) : null;
  const dsId = ds;
  const colId = col;

  return (env) => {
    const d = env.data[dsId];
    if (!d) return { error: `dataset ${dsId} not computed` };
    const values = colId ? d.cols[colId] : null;
    const vals: Scalar[] = [];
    let count = 0;
    for (let i = 0; i < d.n; i++) {
      if (cond) {
        const c = cond(env, i);
        if (isErr(c)) return c;
        if (!truthy(c)) continue;
      }
      count++;
      if (values) {
        const v = values[i];
        if (v !== null && v !== undefined) vals.push(v);
      }
    }
    switch (fn) {
      case "count":
        return count;
      case "distinct":
        return new Set(vals).size;
      case "first":
        return vals.length ? vals[0] : null;
      case "last":
        return vals.length ? vals[vals.length - 1] : null;
    }
    const nums = vals.filter((v): v is number => typeof v === "number");
    if (fn === "sum") return nums.reduce((s, v) => s + v, 0);
    if (!nums.length) return null;
    switch (fn) {
      case "avg":
        return nums.reduce((s, v) => s + v, 0) / nums.length;
      case "min":
        return nums.reduce((m, v) => (v < m ? v : m), nums[0]);
      case "max":
        return nums.reduce((m, v) => (v > m ? v : m), nums[0]);
      case "median": {
        const s = [...nums].sort((a, b) => a - b);
        const mid = s.length >> 1;
        return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
      }
    }
    return { error: `unknown aggregate ${fn}` };
  };
}

export interface Compiled {
  fn: Fn;
  deps: Deps;
}

// Formulas rarely change while values change constantly: cache compiled closures.
// Key includes the catalog signature, because scope checks depend on which ids exist.
const cache = new Map<string, Compiled | FormulaError>();

export function catalogKey(cat: Catalog): string {
  const ds = Object.entries(cat.datasets)
    .map(([k, v]) => `${k}:${[...v].join(",")}`)
    .join(";");
  return `${ds}|${[...cat.params].join(",")}|${[...cat.metrics].join(",")}`;
}

function compileCached(formula: string, scope: Scope, cat: Catalog, catKey: string): Compiled {
  const key = `${scope.kind === "row" ? `row:${scope.ds}` : "metric"}|${catKey}|${formula}`;
  let hit = cache.get(key);
  if (!hit) {
    try {
      const deps = emptyDeps();
      const fn = compileNode(parse(formula), scope, cat, deps);
      hit = { fn, deps };
    } catch (e) {
      hit = e instanceof FormulaError ? e : new FormulaError(String(e));
    }
    if (cache.size > 2000) cache.clear();
    cache.set(key, hit);
  }
  if (hit instanceof FormulaError) throw hit;
  return hit;
}

export function compileRow(formula: string, ds: string, cat: Catalog, catKey = catalogKey(cat)): Compiled {
  return compileCached(formula, { kind: "row", ds }, cat, catKey);
}

export function compileMetric(formula: string, cat: Catalog, catKey = catalogKey(cat)): Compiled {
  return compileCached(formula, { kind: "metric" }, cat, catKey);
}

/** Returns an error message, or null when the formula is valid in its scope. */
export function checkFormula(formula: string, scope: Scope, cat: Catalog): string | null {
  try {
    compileCached(formula, scope, cat, catalogKey(cat));
    return null;
  } catch (e) {
    return (e as Error).message;
  }
}
