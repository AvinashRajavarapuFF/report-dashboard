import { memo, useEffect, useState } from "react";
import type { Parameter } from "../api/types";
import { formatValue, isPercentParam, paramFmt, parseNumberInput } from "../lib/format";
import { useEditor } from "../store/editor";

const KIND_STYLE: Record<Parameter["kind"], string> = {
  assumption: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  target: "bg-blue-500/15 text-blue-700 dark:text-blue-300",
  threshold: "bg-violet-500/15 text-violet-700 dark:text-violet-300",
};

export const ParamControl = memo(function ParamControl({ p }: { p: Parameter }) {
  const setParam = useEditor((s) => s.setParam);
  const pct = isPercentParam(p);
  const toShown = (v: number) => (pct ? +(v * 100).toPrecision(12) : v);
  const [text, setText] = useState(String(toShown(p.value)));
  const [focused, setFocused] = useState(false);

  // reflect external changes (undo, slider) unless the user is typing
  useEffect(() => {
    if (!focused) setText(String(toShown(p.value)));
  }, [p.value, focused]); // toShown only depends on p.control/unit

  const parsed = parseNumberInput(text, pct ? "fraction" : "plain");
  const outOfRange = typeof parsed === "number" && ((p.min !== null && parsed < p.min) || (p.max !== null && parsed > p.max));
  const invalid = parsed === undefined || parsed === null || outOfRange;

  const onText = (s: string) => {
    setText(s);
    const v = parseNumberInput(s, pct ? "fraction" : "plain");
    if (typeof v === "number" && !((p.min !== null && v < p.min) || (p.max !== null && v > p.max))) setParam(p.id, v);
  };

  const step = p.step ?? (pct ? 0.01 : 1);
  return (
    <div className="min-w-0">
      <div className="mb-1 flex items-center gap-2">
        <label htmlFor={`param-${p.id}`} className="truncate text-sm font-medium" title={p.label}>
          {p.label}
        </label>
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${KIND_STYLE[p.kind]}`}>{p.kind}</span>
      </div>
      <div className="flex items-center gap-2">
        {p.control === "slider" && p.min !== null && p.max !== null && (
          <input
            type="range"
            aria-label={`${p.label} slider`}
            className="min-w-0 flex-1"
            min={p.min}
            max={p.max}
            step={step}
            value={p.value}
            onChange={(e) => setParam(p.id, Number(e.target.value))}
          />
        )}
        <div className="relative w-36 shrink-0">
          <input
            id={`param-${p.id}`}
            className={`input tabular pr-11 text-right ${invalid ? "outline-2 outline-red-500" : ""}`}
            inputMode="decimal"
            value={text}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            onChange={(e) => onText(e.target.value)}
            aria-invalid={invalid}
            aria-describedby={`param-${p.id}-why`}
          />
          <span className="muted pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-xs">
            {pct ? "%" : p.unit && p.unit.length <= 4 ? p.unit : ""}
          </span>
        </div>
      </div>
      <p id={`param-${p.id}-why`} className="muted mt-1 line-clamp-2 text-xs" title={p.rationale}>
        {outOfRange
          ? `Allowed: ${p.min !== null ? formatValue(p.min, paramFmt(p)) : "−∞"} to ${p.max !== null ? formatValue(p.max, paramFmt(p)) : "∞"}`
          : p.rationale}
      </p>
    </div>
  );
});
