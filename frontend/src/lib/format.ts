import type { Metric, MetricFormat, Parameter } from "../api/types";
import { type Value, isErr } from "./formula";

export interface Fmt {
  format: MetricFormat;
  unit: string | null;
  decimals: number;
}

const nfCache = new Map<string, Intl.NumberFormat>();

function nf(key: string, opts: Intl.NumberFormatOptions): Intl.NumberFormat {
  let f = nfCache.get(key);
  if (!f) {
    try {
      f = new Intl.NumberFormat(undefined, opts);
    } catch {
      f = new Intl.NumberFormat(undefined, { maximumFractionDigits: opts.maximumFractionDigits });
    }
    nfCache.set(key, f);
  }
  return f;
}

const ISO_CCY = /^[A-Z]{3}$/;

export function formatNumber(v: number, fmt: Fmt): string {
  const d = Math.max(0, Math.min(10, fmt.decimals));
  switch (fmt.format) {
    case "percent":
      return nf(`p${d}`, { style: "percent", minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
    case "currency":
      if (fmt.unit && ISO_CCY.test(fmt.unit))
        return nf(`c${fmt.unit}${d}`, {
          style: "currency",
          currency: fmt.unit,
          minimumFractionDigits: d,
          maximumFractionDigits: d,
        }).format(v);
      return withUnit(nf(`n${d}`, { minimumFractionDigits: d, maximumFractionDigits: d }).format(v), fmt.unit);
    case "integer":
      return withUnit(nf("i", { maximumFractionDigits: 0 }).format(Math.round(v)), fmt.unit);
    default:
      return withUnit(nf(`n${d}`, { minimumFractionDigits: 0, maximumFractionDigits: d }).format(v), fmt.unit);
  }
}

function withUnit(s: string, unit: string | null): string {
  if (!unit || unit === "units") return s;
  if (unit === "%") return `${s}%`;
  return `${s} ${unit}`;
}

export function formatValue(v: Value, fmt: Fmt): string {
  if (isErr(v) || v === null || v === undefined) return "—";
  if (typeof v === "number") return formatNumber(v, fmt);
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

export const metricFmt = (m: Metric): Fmt => ({ format: m.format, unit: m.unit, decimals: m.decimals });

/** Parameters stored as fractions when control is "percent" or unit is "%". */
export const isPercentParam = (p: Parameter): boolean => p.control === "percent" || p.unit === "%";

export function paramFmt(p: Parameter): Fmt {
  if (isPercentParam(p)) return { format: "percent", unit: null, decimals: decimalsFor(p.step, true) };
  if (p.unit && ISO_CCY.test(p.unit)) return { format: "currency", unit: p.unit, decimals: decimalsFor(p.step, false) };
  return { format: "number", unit: p.unit, decimals: decimalsFor(p.step, false, 2) };
}

function decimalsFor(step: number | null, percent: boolean, fallback = 0): number {
  if (!step) return percent ? 1 : fallback;
  const s = percent ? step * 100 : step;
  if (s >= 1) return 0;
  return Math.min(4, Math.ceil(-Math.log10(s) - 1e-9));
}

/** Override from a placeholder like {{@x|number:2}}. */
export function overrideFmt(base: Fmt, override: string | undefined): Fmt {
  if (!override) return base;
  const [kind, dec] = override.split(":");
  const decimals = dec !== undefined ? Number(dec) : kind === "percent" ? 1 : base.decimals;
  if (kind === "percent" || kind === "currency" || kind === "integer" || kind === "number")
    return { format: kind, unit: kind === "percent" ? null : base.unit, decimals };
  return base;
}

/**
 * Parse user input in a cell or parameter. Tolerates "1,234.5", "$12", "12%".
 *   mode "plain":    "12%" -> 12   (data columns with unit "%" store 12 for 12 %)
 *   mode "fraction": "12" or "12%" -> 0.12 (percent parameters are stored as fractions)
 * Returns null for empty input, undefined when it is not a number.
 */
export function parseNumberInput(raw: string, mode: "plain" | "fraction" = "plain"): number | null | undefined {
  const s = raw.trim();
  if (s === "") return null;
  const cleaned = s.replace(/[,\s$€£¥%]/g, "");
  if (!/^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(cleaned)) return undefined;
  const n = Number(cleaned);
  if (!Number.isFinite(n)) return undefined;
  return mode === "fraction" ? n / 100 : n;
}
