import { BarChart, LineChart, PieChart, ScatterChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { ChartType, Column, ReportSpec, Widget } from "../api/types";
import type { ComputedReport } from "../lib/compute";
import { formatNumber } from "../lib/format";
import { type ChartView, buildChartView } from "../lib/views";
import { useEditor } from "../store/editor";

echarts.use([BarChart, LineChart, PieChart, ScatterChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

const CHART_TYPES: { value: ChartType; label: string }[] = [
  { value: "line", label: "Line" },
  { value: "bar", label: "Bar" },
  { value: "stacked_bar", label: "Stacked bar" },
  { value: "area", label: "Area" },
  { value: "pie", label: "Pie" },
  { value: "scatter", label: "Scatter" },
];

interface Theme {
  series: string[];
  surface: string;
  text: string;
  muted: string;
  grid: string;
  axis: string;
}

function readTheme(): Theme {
  const cs = getComputedStyle(document.documentElement);
  const v = (n: string) => cs.getPropertyValue(n).trim();
  return {
    series: Array.from({ length: 8 }, (_, i) => v(`--series-${i + 1}`)),
    surface: v("--surface-1"),
    text: v("--text-primary"),
    muted: v("--text-secondary"),
    grid: v("--grid"),
    axis: v("--axis"),
  };
}

function useTheme(): Theme {
  const [theme, setTheme] = useState(readTheme);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => setTheme(readTheme());
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return theme;
}

function valueFormatter(col: Column | undefined): (v: unknown) => string {
  return (v) => {
    if (typeof v !== "number") return "—";
    const decimals = Math.abs(v) >= 100 ? 0 : 2;
    if (col?.unit && /^[A-Z]{3}$/.test(col.unit)) return formatNumber(v, { format: "currency", unit: col.unit, decimals });
    return formatNumber(v, { format: "number", unit: col?.unit ?? null, decimals });
  };
}

function buildOption(view: ChartView, w: Widget, yCol: Column | undefined, t: Theme): echarts.EChartsCoreOption {
  const fmt = valueFormatter(yCol);
  const textStyle = { color: t.muted, fontFamily: "system-ui, -apple-system, 'Segoe UI', sans-serif" };
  const tooltip = {
    backgroundColor: t.surface,
    borderColor: t.axis,
    textStyle: { color: t.text },
    valueFormatter: fmt,
  };
  const legend = { show: false, top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle };

  if (view.kind === "pie") {
    return {
      color: t.series,
      tooltip: { ...tooltip, trigger: "item" },
      legend: { ...legend, show: view.slices.length > 1, type: "scroll" },
      series: [
        {
          type: "pie",
          radius: ["38%", "60%"],
          center: ["50%", "56%"],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: t.surface, borderWidth: 2, borderRadius: 4 },
          label: {
            color: t.muted,
            formatter: (p: { name: string; percent: number }) => `${p.name}\n${p.percent.toFixed(1)}%`,
          },
          labelLine: { length: 8, length2: 6 },
          data: view.slices,
        },
      ],
    };
  }

  const axisCommon = {
    axisLine: { lineStyle: { color: t.axis } },
    axisTick: { show: false },
    axisLabel: { color: t.muted, hideOverlap: true },
    splitLine: { lineStyle: { color: t.grid } },
  };

  if (view.kind === "scatter") {
    return {
      color: t.series,
      tooltip: { ...tooltip, trigger: "item", valueFormatter: undefined },
      legend: { ...legend, show: view.series.length > 1 },
      grid: { left: 8, right: 16, top: view.series.length > 1 ? 32 : 12, bottom: 8, containLabel: true },
      xAxis: { type: "value", name: view.xLabel, nameLocation: "middle", nameGap: 28, nameTextStyle: textStyle, ...axisCommon },
      yAxis: { type: "value", name: view.yLabel, nameTextStyle: textStyle, ...axisCommon },
      series: view.series.map((s) => ({
        type: "scatter",
        name: s.name,
        data: s.data,
        symbolSize: 8,
        itemStyle: { borderColor: t.surface, borderWidth: 2 },
        large: s.data.length > 2000,
      })),
    };
  }

  if (view.kind !== "cartesian") return {};
  const type = w.chart_type ?? "bar";
  const isBar = type === "bar" || type === "stacked_bar";
  const stacked = type === "stacked_bar";
  const points = view.categories.length;
  const multi = view.series.length > 1;
  return {
    color: t.series,
    tooltip: { ...tooltip, trigger: "axis", axisPointer: { type: isBar ? "shadow" : "line" } },
    legend: { ...legend, show: multi },
    grid: { left: 8, right: 16, top: multi ? 32 : 12, bottom: 8, containLabel: true },
    xAxis: { type: "category", data: view.categories, ...axisCommon, splitLine: { show: false } },
    yAxis: { type: "value", ...axisCommon, axisLine: { show: false }, axisLabel: { ...axisCommon.axisLabel, formatter: (v: number) => fmt(v) } },
    series: view.series.map((s, i) => {
      if (isBar) {
        const top = !stacked || i === view.series.length - 1;
        return {
          type: "bar",
          name: s.name,
          data: s.data,
          stack: stacked ? "total" : undefined,
          barMaxWidth: 28,
          barGap: "15%",
          large: points > 2000,
          // rounded data-end, square at the baseline; 1px surface border = 2px gap between fills
          itemStyle: { borderRadius: top ? [4, 4, 0, 0] : 0, borderColor: t.surface, borderWidth: stacked ? 1 : 0 },
        };
      }
      return {
        type: "line",
        name: s.name,
        data: s.data,
        stack: type === "area" && multi ? "total" : undefined,
        lineStyle: { width: 2 },
        symbol: "circle",
        symbolSize: 8,
        showSymbol: points <= 24,
        sampling: points > 1000 ? "lttb" : undefined,
        areaStyle: type === "area" ? { opacity: 0.25 } : undefined,
        connectNulls: false,
      };
    }),
  };
}

function EChart({ option, label }: { option: echarts.EChartsCoreOption; label: string }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    // one instance per widget, created once; updates go through setOption
    const c = echarts.init(el.current!, undefined, { renderer: "canvas" });
    chart.current = c;
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current!);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true, lazyUpdate: true });
  }, [option]);

  return <div ref={el} className="h-72 w-full" role="img" aria-label={label} />;
}

interface Props {
  w: Widget;
  spec: ReportSpec;
  report: ComputedReport;
}

export const Chart = memo(function Chart({ w, spec, report }: Props) {
  const setWidget = useEditor((s) => s.setWidget);
  const theme = useTheme();
  const [showTable, setShowTable] = useState(false);
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  const view = useMemo(() => buildChartView(w, spec, report), [w, spec, report]);
  const yCol = ds?.columns.find((c) => c.id === w.y?.[0]);
  const option = useMemo(() => buildOption(view, w, yCol, theme), [view, w, yCol, theme]);

  return (
    <div className="card h-full p-4">
      <div className="mb-2 flex items-center gap-2">
        <h3 className="mr-auto truncate font-medium">{w.title}</h3>
        <button className="btn px-2 py-0.5 text-xs" onClick={() => setShowTable((x) => !x)} aria-pressed={showTable}>
          {showTable ? "Chart" : "Table"}
        </button>
        <select
          aria-label="Chart type"
          className="input w-auto py-0.5 text-xs"
          value={w.chart_type ?? "bar"}
          onChange={(e) => setWidget(w.id, { chart_type: e.target.value as ChartType })}
        >
          {CHART_TYPES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
      </div>
      {view.kind === "error" ? (
        <p className="text-sm text-red-600">⚠ {view.message}</p>
      ) : showTable ? (
        <ChartTable view={view} fmt={valueFormatter(yCol)} />
      ) : (
        <EChart option={option} label={w.title} />
      )}
      {w.filter && <p className="muted mt-1 text-xs">Filter: {w.filter}</p>}
    </div>
  );
});

function ChartTable({ view, fmt }: { view: ChartView; fmt: (v: unknown) => string }) {
  if (view.kind === "pie")
    return (
      <div className="max-h-72 overflow-auto">
        <table className="tabular w-full text-sm">
          <tbody>
            {view.slices.map((s) => (
              <tr key={s.name} className="border-b border-black/5 dark:border-white/5">
                <td className="py-1">{s.name}</td>
                <td className="py-1 text-right">{fmt(s.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  if (view.kind === "scatter")
    return (
      <div className="max-h-72 overflow-auto">
        <table className="tabular w-full text-sm">
          <thead>
            <tr className="muted text-left">
              <th>Series</th>
              <th className="text-right">{view.xLabel}</th>
              <th className="text-right">{view.yLabel}</th>
            </tr>
          </thead>
          <tbody>
            {view.series.flatMap((s) =>
              s.data.slice(0, 500).map(([x, y], i) => (
                <tr key={`${s.name}-${i}`}>
                  <td>{s.name}</td>
                  <td className="text-right">{x}</td>
                  <td className="text-right">{fmt(y)}</td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
    );
  if (view.kind !== "cartesian") return null;
  return (
    <div className="max-h-72 overflow-auto">
      <table className="tabular w-full text-sm">
        <thead>
          <tr className="muted text-left">
            <th className="py-1"></th>
            {view.series.map((s) => (
              <th key={s.name} className="py-1 text-right">
                {s.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {view.categories.slice(0, 1000).map((c, i) => (
            <tr key={`${c}-${i}`} className="border-b border-black/5 dark:border-white/5">
              <td className="py-1">{c}</td>
              {view.series.map((s) => (
                <td key={s.name} className="py-1 text-right">
                  {fmt(s.data[i])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
