import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { keys, prefetchDashboard, queryClient, useDashboards } from "../api/hooks";
import type { DashboardSummary } from "../api/types";
import { ConfirmDialog, timeAgo } from "../components/Dialog";
import { Tour, type TourStep, rectOf } from "../components/Tour";
import { seen } from "../lib/tour";
import { useTourRequest } from "../store/tour";

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export default function Home() {
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim(), 200);
  const { data, isLoading, error } = useDashboards(q);
  const [toDelete, setToDelete] = useState<DashboardSummary | null>(null);

  const oprs = useQuery({ queryKey: ["oprs"], queryFn: () => api.oprs(), staleTime: 60_000 });
  const [touring, setTouring] = useState(false);
  const requested = useTourRequest((s) => s.requested);
  const clearRequest = useTourRequest((s) => s.clear);
  const listed = !oprs.isPending; // the OPR list (or its empty message) is on screen
  useEffect(() => {
    if (listed && !seen("home")) setTouring(true);
  }, [listed]);
  useEffect(() => {
    if (requested === "home" && listed) {
      clearRequest();
      setTouring(true);
    }
  }, [requested, listed, clearRequest]);
  const hasOprs = (oprs.data?.length ?? 0) > 0;
  const steps: TourStep[] = [
    { title: "Welcome", text: "This app turns each Platts Oilgram Price Report into a dashboard. Here is a quick look around." },
    {
      rect: () => rectOf('[data-tour="opr-first"]')() ?? rectOf('[data-tour="opr-list"]')(),
      text: hasOprs
        ? "Each card is one report day. Click a card to open its dashboard."
        : "Your report days will show here. To add one, ask Claude Code to run /add-opr.",
    },
    { rect: rectOf('[data-tour="search"]'), text: "Type a date or a word here to find a report." },
    {
      rect: rectOf('[data-tour="new-dashboard"]'),
      text: "Use this to build a dashboard from your own files. It needs an AI connection first.",
    },
    { rect: rectOf('[data-tour="tour-button"]'), text: "Click Tour any time to see these tips again." },
  ];

  const del = useMutation({
    mutationFn: (id: string) => api.deleteDashboard(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.allLists }),
  });

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-2xl font-semibold">Dashboards</h1>
        <input
          className="input max-w-xs"
          placeholder="Search dashboards"
          aria-label="Search dashboards"
          data-tour="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Link to="/dashboards/new" className="btn btn-primary" data-tour="new-dashboard">
          New dashboard
        </Link>
      </div>

      <OprList q={q} />

      {error && <p className="text-red-600">Could not load dashboards: {(error as Error).message}</p>}

      {(isLoading || (data && data.items.length > 0)) && (
        <>
          <h2 className="mb-3 mt-10 text-lg font-semibold">Other dashboards</h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {isLoading &&
              Array.from({ length: 3 }, (_, i) => <div key={i} className="card pulse h-40" aria-hidden />)}
            {data?.items.map((d) => (
              <Card key={d.id} d={d} onDelete={() => setToDelete(d)} />
            ))}
          </div>
        </>
      )}

      {touring && <Tour name="home" steps={steps} onClose={() => setTouring(false)} />}

      <ConfirmDialog
        open={!!toDelete}
        title="Delete dashboard?"
        message={
          <>
            <strong>{toDelete?.title}</strong> and its attachments and history will be deleted. This cannot be undone.
          </>
        }
        confirmLabel="Delete"
        danger
        onCancel={() => setToDelete(null)}
        onConfirm={() => {
          if (toDelete) del.mutate(toDelete.id);
          setToDelete(null);
        }}
      />
    </div>
  );
}

/** Platts OPR dashboards, newest first, like the OPR index page. */
function OprList({ q }: { q: string }) {
  const { data, isLoading, error } = useQuery({ queryKey: ["oprs"], queryFn: () => api.oprs(), staleTime: 60_000 });
  const needle = q.toLowerCase();
  const items = (data ?? []).filter(
    (o) => !needle || `${o.date_label} ${o.date} ${o.index_lead.join(" ")}`.toLowerCase().includes(needle),
  );
  return (
    <section data-tour="opr-list">
      <h2 className="text-lg font-semibold">Platts Oilgram Price Report — trader dashboards</h2>
      <p className="muted mb-4 text-sm">
        One dashboard per OPR issue, newest first. Source library:{" "}
        <a
          className="underline"
          href="https://qh-apps.corp.hertshtengroup.com/live-dashboard/energy/platts"
          target="_blank"
          rel="noopener noreferrer"
        >
          Platts on the live dashboard ↗
        </a>
      </p>
      {error && <p className="text-red-600">Could not load OPR dashboards: {(error as Error).message}</p>}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {isLoading && Array.from({ length: 3 }, (_, i) => <div key={i} className="card pulse h-48" aria-hidden />)}
        {items.map((o, i) => (
          <Link
            key={o.date}
            to={`/opr/${o.date}`}
            className="card flex flex-col p-4 transition hover:shadow-md"
            data-tour={i === 0 ? "opr-first" : undefined}
          >
            <span className="text-lg font-bold">{o.date_label}</span>
            <span className="muted text-xs">
              Volume {o.volume} / Issue {o.issue}
            </span>
            <ul className="my-3 list-disc space-y-1 pl-5 text-sm">
              {o.index_lead.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
            <span className="mt-auto text-sm text-[#257de0]">Open dashboard →</span>
          </Link>
        ))}
      </div>
      {data && items.length === 0 && (
        <p className="muted mt-6 text-center">
          {q
            ? "No OPR dashboards match your search."
            : "No OPR dashboards yet. To add one, open this project in Claude Code and type /add-opr."}
        </p>
      )}
    </section>
  );
}

function StatusChip({ status }: { status: DashboardSummary["status"] }) {
  if (status === "ready") return null;
  const generating = status === "generating";
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${generating ? "pulse" : ""}`}
      style={{
        background: generating ? "rgba(51,140,237,0.15)" : "rgba(220,60,61,0.15)",
        color: generating ? "#338ced" : "#dc3c3d",
      }}
    >
      {generating ? "● Generating" : "✕ Failed"}
    </span>
  );
}

function Card({ d, onDelete }: { d: DashboardSummary; onDelete: () => void }) {
  const navigate = useNavigate();
  const open = () => navigate(`/dashboards/${d.id}`);
  return (
    <div
      className="card group relative flex cursor-pointer flex-col p-4 transition hover:shadow-md"
      onMouseEnter={() => prefetchDashboard(d.id)}
      onFocus={() => prefetchDashboard(d.id)}
      onClick={open}
    >
      <div className="mb-1 flex items-start gap-2">
        <Link
          to={`/dashboards/${d.id}`}
          className="mr-auto line-clamp-2 font-semibold hover:underline"
          onClick={(e) => e.stopPropagation()}
        >
          {d.title}
        </Link>
        <StatusChip status={d.status} />
      </div>
      <p className="muted mb-3 line-clamp-2 text-sm">{d.summary ?? (d.status === "generating" ? "Building this report…" : "")}</p>
      {d.preview && d.preview.length > 0 && (
        <dl className="mb-3 grid grid-cols-3 gap-2">
          {d.preview.map((p) => (
            <div key={p.label} className="min-w-0">
              <dt className="muted truncate text-xs">{p.label}</dt>
              <dd className="truncate font-semibold">{p.value}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="mt-auto flex items-center text-xs">
        <span className="muted mr-auto">Updated {timeAgo(d.updated_at)}</span>
        <button
          className="btn btn-danger px-2 py-0.5 text-xs opacity-0 group-hover:opacity-100 focus:opacity-100"
          aria-label={`Delete ${d.title}`}
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
        >
          Delete
        </button>
      </div>
    </div>
  );
}
