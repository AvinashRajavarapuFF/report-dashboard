import { useEffect, useState } from "react";
import { keys, queryClient } from "../api/hooks";
import type { Status } from "../api/types";

export interface GenerationProgress {
  phase: string;
  chars: number;
  error: string | null;
}

/** While status is "generating", follow the SSE stream; refresh queries when it ends. */
export function useGeneration(id: string, status: Status | undefined): GenerationProgress {
  const [p, setP] = useState<GenerationProgress>({ phase: "starting", chars: 0, error: null });

  useEffect(() => {
    if (status !== "generating") return;
    setP({ phase: "starting", chars: 0, error: null });
    const es = new EventSource(`/api/dashboards/${id}/events`);
    const done = () => {
      es.close();
      void queryClient.invalidateQueries({ queryKey: keys.detail(id) });
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
    };
    es.addEventListener("status", (e) => {
      const d = JSON.parse((e as MessageEvent).data) as { phase?: string };
      if (d.phase) setP((x) => ({ ...x, phase: d.phase! }));
    });
    es.addEventListener("progress", (e) => {
      const d = JSON.parse((e as MessageEvent).data) as { chars: number };
      setP((x) => ({ ...x, phase: x.phase === "starting" ? "analysing" : x.phase, chars: d.chars }));
    });
    es.addEventListener("ready", done);
    es.addEventListener("failed", (e) => {
      const d = JSON.parse((e as MessageEvent).data) as { error: string };
      setP((x) => ({ ...x, error: d.error }));
      done();
    });
    return () => es.close();
  }, [id, status]);

  return p;
}
