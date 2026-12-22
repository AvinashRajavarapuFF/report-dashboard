import { memo, useMemo, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import type { NarrativeBasis, ReportSpec, Widget } from "../api/types";
import type { ComputedReport } from "../lib/compute";
import { isNarrativeStale, substitutePlaceholders } from "../lib/placeholders";
import { useEditor } from "../store/editor";

// react-markdown never renders raw HTML (default). Placeholders arrive as #ph-* links and
// become highlighted spans; images are reduced to their alt text (no remote loads).
const components: Components = {
  a({ href, children }) {
    if (href?.startsWith("#ph-")) {
      const kind = href[4];
      const id = href.slice(6);
      if (kind === "x") return <span className="ph-missing">[missing: {id}]</span>;
      return (
        <span className="ph tabular" title={kind === "m" ? `Metric @${id}` : `Assumption $${id}`}>
          {children}
        </span>
      );
    }
    return (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="underline">
        {children}
      </a>
    );
  },
  img({ alt }) {
    return <span>{alt}</span>;
  },
};

interface Props {
  w: Widget;
  spec: ReportSpec;
  report: ComputedReport;
  basis: NarrativeBasis | null;
  onRefresh: () => void;
  refreshing: boolean;
}

export const Narrative = memo(function Narrative({ w, spec, report, basis, onRefresh, refreshing }: Props) {
  const setWidget = useEditor((s) => s.setWidget);
  const [editing, setEditing] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const markdown = w.markdown ?? "";
  const rendered = useMemo(() => substitutePlaceholders(markdown, spec, report), [markdown, spec, report]);
  const stale = useMemo(() => isNarrativeStale(markdown, basis, report), [markdown, basis, report]);

  const insert = (token: string) => {
    const el = area.current;
    if (!el) return;
    const { selectionStart: a, selectionEnd: b } = el;
    const next = markdown.slice(0, a) + token + markdown.slice(b);
    setWidget(w.id, { markdown: next });
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(a + token.length, a + token.length);
    });
  };

  return (
    <div className="card h-full p-4">
      <div className="mb-2 flex items-center gap-2">
        <h3 className="mr-auto font-medium">{w.title}</h3>
        <button className="btn px-2 py-0.5 text-xs" onClick={() => setEditing((x) => !x)} aria-pressed={editing}>
          {editing ? "Done" : "Edit text"}
        </button>
      </div>
      {stale && !editing && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
          <span className="mr-auto">⚠ Numbers changed since this text was written.</span>
          <button className="btn px-2 py-0.5 text-xs" onClick={onRefresh} disabled={refreshing}>
            {refreshing ? "Refreshing…" : "Refresh narrative"}
          </button>
        </div>
      )}
      {editing ? (
        <div>
          <textarea
            ref={area}
            className="input min-h-40 font-mono text-xs"
            value={markdown}
            onChange={(e) => setWidget(w.id, { markdown: e.target.value })}
            aria-label={`${w.title} (Markdown)`}
          />
          <p className="muted mt-2 text-xs">Insert a live value (keeps the text in sync with the data):</p>
          <div className="mt-1 flex flex-wrap gap-1">
            {spec.metrics.map((m) => (
              <button key={m.id} className="btn px-2 py-0 text-xs" onClick={() => insert(`{{@${m.id}}}`)} title={m.description}>
                @{m.id}
              </button>
            ))}
            {spec.parameters.map((p) => (
              <button key={p.id} className="btn px-2 py-0 text-xs" onClick={() => insert(`{{$${p.id}}}`)} title={p.rationale}>
                ${p.id}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="prose-sm text-sm leading-relaxed">
          <Markdown components={components}>{rendered}</Markdown>
        </div>
      )}
    </div>
  );
});
