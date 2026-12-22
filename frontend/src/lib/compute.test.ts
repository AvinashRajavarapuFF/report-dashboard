import { readFileSync } from "node:fs";
import { produce } from "immer";
import { describe, expect, it } from "vitest";
import type { ReportSpec } from "../api/types";
import { computeReport } from "./compute";
import { isErr } from "./formula";
import { isNarrativeStale, metricBasis, substitutePlaceholders } from "./placeholders";
import { buildChartView } from "./views";

const load = (rel: string): ReportSpec => JSON.parse(readFileSync(new URL(rel, import.meta.url), "utf-8"));
const sample = () => load("../../../shared/sample-spec.json");
const seed = () => load("../../../backend/app/sample_spec.json");

describe("computeReport on the sample spec", () => {
  it("computes columns and metrics", () => {
    const r = computeReport(sample());
    expect(r.data.sales.cols.revenue).toEqual([6000, 4950, 7000, 5225]);
    expect(r.metrics.total_revenue).toBe(23175);
    expect(r.metrics.eu_share).toBeCloseTo(13000 / 23175, 12);
    expect(r.metrics.vs_target).toBeCloseTo((23175 - 25000) / 25000, 12);
  });

  it("editing units row 1 to 200 updates every dependent value", () => {
    const base = sample();
    const before = computeReport(base);
    const edited = produce(base, (d) => {
      d.datasets[0].rows[0][2] = 200;
    });
    const r = computeReport(edited);
    expect(r.metrics.total_revenue).toBe(27175); // 200*50 + 90*55 + 140*50 + 95*55
    expect(r.metrics.eu_share).toBeCloseTo(17000 / 27175, 12);
    expect(r.metrics.vs_target).toBeCloseTo((27175 - 25000) / 25000, 12);
    expect(r.metrics.total_revenue).not.toBe(before.metrics.total_revenue);

    const chart = buildChartView(edited.sections[0].widgets[1], edited, r);
    expect(chart.kind).toBe("cartesian");
    if (chart.kind === "cartesian") {
      expect(chart.categories).toEqual(["2026-07-01", "2026-08-01"]);
      expect(chart.series.find((s) => s.name === "EU")!.data).toEqual([10000, 7000]);
    }
    const md = substitutePlaceholders(edited.sections[0].widgets[2].markdown!, edited, r);
    expect(md).toContain("(#ph-m-total_revenue)");
    expect(md).toMatch(/27,175/);
    expect(md).toMatch(/8\.7%/); // vs target
  });

  it("parameter edit recomputes metrics, not datasets", () => {
    const base = sample();
    const a = computeReport(base);
    const b = computeReport(produce(base, (d) => void (d.parameters[0].value = 20000)));
    expect(b.data.sales).toBe(a.data.sales); // dataset stage reused (rows identity unchanged)
    expect(b.metrics.vs_target).toBeCloseTo((23175 - 20000) / 20000, 12);
  });

  it("isolates a formula error to one metric", () => {
    const r = computeReport(produce(sample(), (d) => void (d.metrics[1].formula = "sum(sales.nope)")));
    expect(isErr(r.metrics.eu_share)).toBe(true);
    expect(r.metrics.total_revenue).toBe(23175);
    expect(r.formulaErrors["metric:eu_share"]).toContain("unknown column sales.nope");
  });

  it("detects metric cycles", () => {
    const r = computeReport(produce(sample(), (d) => void (d.metrics[0].formula = "@vs_target + 1")));
    expect(r.formulaErrors["metric:total_revenue"]).toContain("dependency cycle");
    expect(isErr(r.metrics.total_revenue)).toBe(true);
    expect(isErr(r.metrics.vs_target)).toBe(true);
  });

  it("flags narrative as stale when a referenced metric moves > 1%", () => {
    const base = sample();
    const basis = metricBasis(computeReport(base));
    const md = base.sections[0].widgets[2].markdown!;
    const same = computeReport(produce(base, (d) => void (d.datasets[0].rows[0][2] = 120.2)));
    expect(isNarrativeStale(md, basis, same)).toBe(false);
    const moved = computeReport(produce(base, (d) => void (d.datasets[0].rows[0][2] = 200)));
    expect(isNarrativeStale(md, basis, moved)).toBe(true);
  });
});

describe("seed spec", () => {
  it("computes without errors; discount parameter feeds net revenue", () => {
    const s = seed();
    const r = computeReport(s);
    expect(r.formulaErrors).toEqual({});
    const gross = r.metrics.total_revenue as number;
    expect(r.metrics.net_revenue).toBeCloseTo(gross * 0.95, 6);
    const r2 = computeReport(produce(s, (d) => void (d.parameters[1].value = 0.1)));
    expect(r2.metrics.net_revenue).toBeCloseTo(gross * 0.9, 6);
  });

  it("10k rows: full recompute well within budget", () => {
    const s = produce(seed(), (d) => {
      const base = d.datasets[0].rows;
      d.datasets[0].rows = Array.from({ length: 10_000 }, (_, i) => [...base[i % base.length]]);
    });
    computeReport(s); // warm caches (compile)
    const edited = produce(s, (d) => void (d.datasets[0].rows[5][2] = 999));
    const t = performance.now();
    const r = computeReport(edited);
    const ms = performance.now() - t;
    expect(isErr(r.metrics.total_revenue)).toBe(false);
    expect(ms).toBeLessThan(50);
  });
});
