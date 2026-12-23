import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Route, Routes, useLocation } from "react-router-dom";
import { queryClient } from "./api/hooks";
import { ConnectBadge } from "./components/ConnectBadge";
import "./index.css";
import type { TourName } from "./lib/tour";
import Home from "./pages/Home";
import { useTourRequest } from "./store/tour";

// Home stays small: the Dashboard page (ECharts, editor) is its own chunk.
const Dashboard = lazy(() => import("./pages/Dashboard"));
const NewDashboard = lazy(() => import("./pages/NewDashboard"));
const Settings = lazy(() => import("./pages/Settings"));
const OprDashboard = lazy(() => import("./pages/OprDashboard"));

/** Shows the current page's tips again (Home and OPR pages have a tour). */
function TourButton() {
  const path = useLocation().pathname;
  const request = useTourRequest((s) => s.request);
  const name: TourName | null = path === "/" ? "home" : path.startsWith("/opr/") ? "opr" : null;
  if (!name) return null;
  return (
    <button className="btn" data-tour="tour-button" onClick={() => request(name)} title="Show the tips again">
      Tour
    </button>
  );
}

function Shell() {
  const fullWidth = useLocation().pathname.startsWith("/opr/"); // the OPR page brings its own layout
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 border-b border-black/10 bg-[var(--surface-1)] dark:border-white/10">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between px-4">
          <Link to="/" className="font-semibold">
            Report Dashboards
          </Link>
          <div className="flex items-center gap-2">
            <TourButton />
            <ConnectBadge />
          </div>
        </div>
      </header>
      <main className={fullWidth ? "" : "mx-auto max-w-7xl px-4 py-6"}>
        <Suspense fallback={null}>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/dashboards/new" element={<NewDashboard />} />
            <Route path="/dashboards/:id" element={<Dashboard />} />
            <Route path="/opr/:date" element={<OprDashboard />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<p className="muted">Page not found.</p>} />
          </Routes>
        </Suspense>
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Shell />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
