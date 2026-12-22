import { QueryClient, keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "./client";

export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1 } },
});

export const keys = {
  list: (q: string) => ["dashboards", q] as const,
  allLists: ["dashboards"] as const,
  detail: (id: string) => ["dashboard", id] as const,
  versions: (id: string) => ["versions", id] as const,
  claude: ["claude-status"] as const,
  providers: ["providers"] as const,
};

/** Active provider (Claude or Gemini) plus both connections. Drives the badge and the Create button. */
export const useProviders = () =>
  useQuery({ queryKey: keys.providers, queryFn: () => api.providers(), staleTime: 60_000 });

/** Name of the active AI provider for UI copy ("Claude" / "Gemini"). */
export const useAiName = () => useProviders().data?.active_name ?? "AI";

/** Re-read connection state after a connect/disconnect/switch. */
export const refreshProviders = async (force = false) => {
  queryClient.setQueryData(keys.providers, await api.providers(force));
  void queryClient.invalidateQueries({ queryKey: keys.claude });
};

export const useDashboards = (q: string) =>
  useQuery({
    queryKey: keys.list(q),
    queryFn: () => api.listDashboards(q),
    placeholderData: keepPreviousData,
    // poll only while something is generating
    refetchInterval: (query) => (query.state.data?.items.some((d) => d.status === "generating") ? 3000 : false),
  });

export const useDashboard = (id: string) =>
  useQuery({ queryKey: keys.detail(id), queryFn: () => api.getDashboard(id), staleTime: 0 });

export const useClaudeStatus = () =>
  useQuery({ queryKey: keys.claude, queryFn: () => api.claudeStatus(), staleTime: 60_000 });

export const prefetchDashboard = (id: string) => {
  void queryClient.prefetchQuery({ queryKey: keys.detail(id), queryFn: () => api.getDashboard(id), staleTime: 10_000 });
  void import("../pages/Dashboard"); // warm the lazy chunk too
};
