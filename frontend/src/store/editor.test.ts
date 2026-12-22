import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DashboardDetail, ReportSpec } from "../api/types";
import { flushSave } from "../hooks/useAutosave";
import { computeReport } from "../lib/compute";
import { isDirty, useEditor } from "./editor";

const spec = (): ReportSpec => JSON.parse(readFileSync(new URL("../../../shared/sample-spec.json", import.meta.url), "utf-8"));
const detail = (): DashboardDetail => ({
  id: "d1",
  title: "T",
  requirement: "R",
  status: "ready",
  spec: spec(),
  version: 3,
  narrative_basis: null,
  attachments: [],
  error: null,
  updated_at: "2026-01-01T00:00:00Z",
});

beforeEach(() => {
  useEditor.getState().load(detail());
  vi.restoreAllMocks();
});

describe("editor store", () => {
  it("undo/redo round trip restores identical specs", () => {
    const s0 = useEditor.getState().spec!;
    useEditor.getState().setCell("sales", 0, "units", 200);
    const s1 = useEditor.getState().spec!;
    expect(computeReport(s1).metrics.total_revenue).toBe(27175);
    useEditor.getState().undo();
    expect(useEditor.getState().spec).toEqual(s0);
    expect(computeReport(useEditor.getState().spec!).metrics.total_revenue).toBe(23175);
    useEditor.getState().redo();
    expect(useEditor.getState().spec).toEqual(s1);
    expect(isDirty(useEditor.getState())).toBe(true);
  });

  it("structural sharing: untouched datasets keep identity", () => {
    const before = useEditor.getState().spec!;
    useEditor.getState().setParam("revenue_target", 1000);
    const after = useEditor.getState().spec!;
    expect(after.datasets).toBe(before.datasets);
    expect(after.parameters).not.toBe(before.parameters);
  });

  it("coalesces a burst of edits to the same parameter into one undo step", () => {
    const e = useEditor.getState();
    e.setParam("revenue_target", 1);
    e.setParam("revenue_target", 2);
    e.setParam("revenue_target", 3);
    expect(useEditor.getState().past.length).toBe(1);
    useEditor.getState().undo();
    expect(useEditor.getState().spec!.parameters[0].value).toBe(25000);
  });

  it("a new edit clears the redo stack", () => {
    const e = useEditor.getState();
    e.setCell("sales", 0, "units", 1);
    e.undo();
    expect(useEditor.getState().future.length).toBe(1);
    useEditor.getState().setCell("sales", 1, "units", 2);
    expect(useEditor.getState().future.length).toBe(0);
  });
});

describe("autosave", () => {
  const respond = (status: number, body: unknown) =>
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(body), { status }));

  it("saves spec + preview with the current version, then marks saved", async () => {
    const f = respond(200, { version: 4, updated_at: "x" });
    useEditor.getState().setCell("sales", 0, "units", 200);
    expect(await flushSave()).toBe(true);
    const body = JSON.parse((f.mock.calls[0][1] as RequestInit).body as string);
    expect(body.version).toBe(3);
    expect(body.spec.datasets[0].rows[0][2]).toBe(200);
    expect(body.preview[0]).toEqual({ label: "Revenue", value: expect.stringMatching(/27,175/) });
    expect(useEditor.getState().version).toBe(4);
    expect(useEditor.getState().saveState).toBe("saved");
  });

  it("basis-only change does not resend the spec", async () => {
    const f = respond(200, { version: 4, updated_at: "x" });
    useEditor.getState().setBasis({ total_revenue: 1 });
    await flushSave();
    const body = JSON.parse((f.mock.calls[0][1] as RequestInit).body as string);
    expect(body.spec).toBeUndefined();
    expect(body.narrative_basis).toEqual({ total_revenue: 1 });
  });

  it("409 -> conflict; keep mine re-sends on the server version", async () => {
    respond(409, { current_version: 7 });
    useEditor.getState().setCell("sales", 0, "units", 200);
    expect(await flushSave()).toBe(false);
    expect(useEditor.getState().saveState).toBe("conflict");
    useEditor.getState().keepMine();
    expect(useEditor.getState().version).toBe(7);
    const f = respond(200, { version: 8, updated_at: "x" });
    expect(await flushSave()).toBe(true);
    expect(JSON.parse((f.mock.calls[0][1] as RequestInit).body as string).version).toBe(7);
  });

  it("422 keeps the local edit and exposes errors", async () => {
    respond(422, { errors: [{ path: "metrics[0].formula", message: "unknown column" }] });
    useEditor.getState().setMetric("total_revenue", { formula: "sum(sales.units)" });
    await flushSave();
    expect(useEditor.getState().saveState).toBe("invalid");
    expect(useEditor.getState().errors[0].path).toBe("metrics[0].formula");
    expect(useEditor.getState().spec!.metrics[0].formula).toBe("sum(sales.units)");
  });
});
