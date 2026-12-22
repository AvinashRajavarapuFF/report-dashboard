import { readFileSync } from "node:fs";
import { produce } from "immer";
import { describe, expect, it } from "vitest";
import type { ReportSpec } from "../api/types";
import { computeReport } from "./compute";
import { buildExportModel, narrativeText } from "./exportModel";

const sample = (): ReportSpec =>
  JSON.parse(readFileSync(new URL("../../../shared/sample-spec.json", import.meta.url), "utf-8"));

describe("buildExportModel", () => {
  const spec = sample();
  const report = computeReport(spec);
  const model = buildExportModel(spec, report, 5, null);

  it("carries the version and every metric with its computed value and display text", () => {
    expect(model.version).toBe(5);
    const rev = model.metrics.find((m) => m.id === "total_revenue")!;
    expect(rev.value).toBe(120 * 50 + 90 * 55 + 140 * 50 + 95 * 55);
    expect(rev.text).toMatch(/23,175/);
    expect(rev.formula).toBe("sum(sales.revenue)");
    expect(rev.error).toBeNull();
  });

  it("fills computed dataset columns", () => {
    const ds = model.datasets[0];
    const rev = ds.columns.findIndex((c) => c.id === "revenue");
    expect(ds.rows.map((r) => r[rev])).toEqual([6000, 4950, 7000, 5225]);
  });

  it("exports chart data as plotted: categories x series", () => {
    const chart = model.widgets.find((w) => w.type === "chart")!;
    expect(chart.headers).toEqual(["Month", "EU", "US"]);
    expect(chart.rows).toEqual([
      ["2026-07-01", 6000, 4950],
      ["2026-08-01", 7000, 5225],
    ]);
    expect(chart.settings).toContain("Grouped by: Region");
  });

  it("writes narrative as plain text with current numbers", () => {
    const text = model.widgets.find((w) => w.type === "text")!.text!;
    expect(text).not.toContain("{{");
    expect(text).not.toContain("**");
    expect(text).toMatch(/^• Revenue is \S*23,175, -7\.3% vs the/); // currency symbol depends on locale
    expect(text).toContain("\n• EU is 56.1% of revenue.");
  });

  it("follows edits and marks stale narrative", () => {
    const basis = { total_revenue: 23175, eu_share: 13000 / 23175, vs_target: -0.073 };
    const edited = produce(spec, (s) => {
      s.datasets[0].rows[0][2] = 1000;
    });
    const m = buildExportModel(edited, computeReport(edited), 6, basis);
    expect(m.metrics.find((x) => x.id === "total_revenue")!.value).toBe(1000 * 50 + 4950 + 7000 + 5225);
    expect(m.widgets.find((w) => w.type === "text")!.stale).toBe(true);
  });

  it("narrativeText drops Markdown links and headings", () => {
    expect(narrativeText("## Head\n[a link](http://x) and __b__", spec, report)).toBe("Head\na link and b");
  });
});
