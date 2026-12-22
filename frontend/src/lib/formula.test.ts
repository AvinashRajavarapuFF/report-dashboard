import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { type Catalog, type Env, type Scalar, compileMetric, compileRow, isErr, parse } from "./formula";

interface Case {
  f: string;
  ok: boolean;
  value?: Scalar;
  rowValues?: Scalar[];
  error?: string;
}
const fixtures = JSON.parse(readFileSync(new URL("../../../shared/formula-cases.json", import.meta.url), "utf-8")) as {
  context: {
    datasets: Record<string, { columns: string[]; rows: Scalar[][] }>;
    params: Record<string, number>;
    metrics: Record<string, number>;
  };
  metric: Case[];
  row: Case[];
};

const ctx = fixtures.context;
const cat: Catalog = {
  datasets: Object.fromEntries(Object.entries(ctx.datasets).map(([k, v]) => [k, new Set(v.columns)])),
  params: new Set(Object.keys(ctx.params)),
  metrics: new Set(Object.keys(ctx.metrics)),
};
const env: Env = {
  data: Object.fromEntries(
    Object.entries(ctx.datasets).map(([k, v]) => [
      k,
      { n: v.rows.length, cols: Object.fromEntries(v.columns.map((c, j) => [c, v.rows.map((r) => r[j])])) },
    ]),
  ),
  params: ctx.params,
  metrics: ctx.metrics,
};

describe("shared fixtures: metric scope", () => {
  for (const c of fixtures.metric) {
    it(c.f || "<empty>", () => {
      if (!c.ok) {
        expect(() => compileMetric(c.f, cat)).toThrowError(c.error);
        return;
      }
      const v = compileMetric(c.f, cat).fn(env, 0);
      expect(isErr(v)).toBe(false);
      if (typeof c.value === "number") expect(v).toBeCloseTo(c.value, 9);
      else expect(v).toEqual(c.value);
    });
  }
});

describe("shared fixtures: row scope", () => {
  for (const c of fixtures.row) {
    it(c.f, () => {
      if (!c.ok) {
        expect(() => compileRow(c.f, "sales", cat)).toThrowError(c.error);
        return;
      }
      const fn = compileRow(c.f, "sales", cat).fn;
      const vals = c.rowValues!.map((_, i) => fn(env, i));
      vals.forEach((v, i) => {
        const want = c.rowValues![i];
        if (typeof want === "number") expect(v).toBeCloseTo(want, 9);
        else expect(v).toEqual(want);
      });
    });
  }
});

describe("parser", () => {
  it("not binds looser than comparison", () => {
    expect(parse("not a == b")).toEqual({
      k: "un",
      op: "not",
      a: { k: "bin", op: "==", a: { k: "col", name: "a" }, b: { k: "col", name: "b" } },
    });
  });
  it("string escapes", () => {
    expect(parse('"a \\"b\\""')).toEqual({ k: "str", v: 'a "b"' });
  });
  it("type errors are values, not exceptions", () => {
    const v = compileMetric('"x" * 2', cat).fn(env, 0);
    expect(isErr(v)).toBe(true);
  });
});
