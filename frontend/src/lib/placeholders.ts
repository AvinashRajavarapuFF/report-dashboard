import type { ReportSpec } from "../api/types";
import type { ComputedReport } from "./compute";
import { isErr } from "./formula";
import { formatValue, metricFmt, overrideFmt, paramFmt } from "./format";

export const PLACEHOLDER_RE = /\{\{\s*([@$])([A-Za-z0-9_]+)\s*(?:\|\s*([a-z]+(?::\d+)?))?\s*\}\}/g;

/** Metric ids referenced by a text widget. */
export function placeholderMetricIds(markdown: string): string[] {
  const out = new Set<string>();
  for (const m of markdown.matchAll(PLACEHOLDER_RE)) if (m[1] === "@") out.add(m[2]);
  return [...out];
}

/**
 * Replace placeholders with Markdown links whose href encodes the source; the Narrative
 * widget renders those links as highlighted spans. No raw HTML is ever produced.
 *   {{@total}} -> [$27,175](#ph-m-total)      unknown -> [missing: x](#ph-x-x)
 */
export function substitutePlaceholders(markdown: string, spec: ReportSpec, report: ComputedReport): string {
  return markdown.replace(PLACEHOLDER_RE, (_all, sigil: string, id: string, override?: string) => {
    if (sigil === "@") {
      const m = spec.metrics.find((x) => x.id === id);
      if (!m) return `[missing: ${id}](#ph-x-${id})`;
      const v = report.metrics[id];
      const text = isErr(v) ? "—" : formatValue(v, overrideFmt(metricFmt(m), override));
      return `[${escapeLinkText(text)}](#ph-m-${id})`;
    }
    const p = spec.parameters.find((x) => x.id === id);
    if (!p) return `[missing: ${id}](#ph-x-${id})`;
    return `[${escapeLinkText(formatValue(p.value, overrideFmt(paramFmt(p), override)))}](#ph-p-${id})`;
  });
}

function escapeLinkText(s: string): string {
  return s.replace(/[[\]\\*_`]/g, (c) => `\\${c}`);
}

/** True when any referenced metric moved > 1% (or changed sign) since the text was written. */
export function isNarrativeStale(
  markdown: string,
  basis: Record<string, number | null> | null,
  report: ComputedReport,
): boolean {
  if (!basis) return false;
  for (const id of placeholderMetricIds(markdown)) {
    if (!(id in basis)) continue;
    const before = basis[id];
    const now = report.metrics[id];
    const nowNum = typeof now === "number" ? now : null;
    if (before === null || nowNum === null) {
      if (before !== nowNum) return true;
      continue;
    }
    if (Math.sign(before) !== Math.sign(nowNum)) return true;
    const denom = Math.abs(before) || 1;
    if (Math.abs(nowNum - before) / denom > 0.01) return true;
  }
  return false;
}

/** Numeric metric values, saved as narrative_basis when Claude (re)writes the text. */
export function metricBasis(report: ComputedReport): Record<string, number | null> {
  const out: Record<string, number | null> = {};
  for (const [id, v] of Object.entries(report.metrics)) out[id] = typeof v === "number" ? v : null;
  return out;
}

/** Formatted metric values sent to Claude for a narrative refresh. */
export function formattedMetrics(spec: ReportSpec, report: ComputedReport): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of spec.metrics) out[m.id] = formatValue(report.metrics[m.id], metricFmt(m));
  return out;
}
