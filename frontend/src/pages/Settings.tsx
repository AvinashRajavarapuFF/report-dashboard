import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { keys, queryClient, refreshProviders, useClaudeStatus, useProviders } from "../api/hooks";
import type { ConsoleLogin, ProviderId } from "../api/types";

const LOGIN_KEY = ["console-login"] as const;
const active = (s?: ConsoleLogin["state"]) => s === "starting" || s === "waiting";

function Dot({ state }: { state: "loading" | "ok" | "off" }) {
  const bg = state === "loading" ? "#9c9c9c" : state === "ok" ? "#0aac23" : "#dc3c3d";
  return <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: bg }} aria-hidden />;
}

/** Password field + Connect button. The key is cleared from the page after every attempt. */
function KeyForm({
  id,
  label,
  placeholder,
  onSubmit,
  pending,
  error,
}: {
  id: string;
  label: string;
  placeholder: string;
  onSubmit: (key: string) => Promise<unknown>;
  pending: boolean;
  error: unknown;
}) {
  const [key, setKey] = useState("");
  return (
    <form
      className="card mb-4 p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (key.trim()) void onSubmit(key.trim()).finally(() => setKey(""));
      }}
    >
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      <p className="muted mb-2 text-xs">Stored encrypted on the server. It is never sent back to the browser and never logged.</p>
      <div className="flex gap-2">
        <input
          id={id}
          type="password"
          autoComplete="off"
          className="input"
          placeholder={placeholder}
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        <button className="btn btn-primary" disabled={!key.trim() || pending}>
          {pending ? "Checking…" : "Connect"}
        </button>
      </div>
      {error ? <p className="mt-2 text-sm text-red-600">{(error as Error).message}</p> : null}
    </form>
  );
}

// ---------------------------------------------------------------- which provider generates reports

function ProviderPicker() {
  const { data } = useProviders();
  const choose = useMutation({
    mutationFn: (p: ProviderId) => api.setActiveProvider(p),
    onSuccess: (s) => queryClient.setQueryData(keys.providers, s),
  });
  if (!data) return null;
  const option = (id: ProviderId, name: string, detail: string, connected: boolean) => (
    <label
      key={id}
      className={`card flex flex-1 cursor-pointer items-start gap-3 p-3 ${data.active === id ? "ring-2 ring-blue-500" : ""}`}
    >
      <input
        type="radio"
        name="provider"
        className="mt-1"
        checked={data.active === id}
        onChange={() => choose.mutate(id)}
        disabled={choose.isPending}
      />
      <span className="min-w-0">
        <span className="flex items-center gap-2 font-medium">
          <Dot state={connected ? "ok" : "off"} />
          {name}
        </span>
        <span className="muted block truncate text-xs">{connected ? detail : "Not connected"}</span>
      </span>
    </label>
  );
  return (
    <section className="mb-8">
      <h2 className="mb-2 text-base font-semibold">Generate reports with</h2>
      <div className="flex gap-3">
        {option("claude", "Claude", "claude-opus-5-5", data.claude.connected)}
        {option("gemini", "Gemini", data.gemini.model ?? "", data.gemini.connected)}
      </div>
      <p className="muted mt-2 text-xs">
        Used for new dashboards, Regenerate and Refresh narrative. Both use the same report prompt and the same validation.
      </p>
    </section>
  );
}

// ---------------------------------------------------------------- Claude

/** Sign in with a Claude Console account: the server runs `ant auth login`, the browser approves. */
function ConsoleSignIn({ keyStored }: { keyStored: boolean }) {
  const { data: login } = useQuery({
    queryKey: LOGIN_KEY,
    queryFn: () => api.consoleLogin(),
    refetchInterval: (q) => (active(q.state.data?.state) ? 1500 : false),
  });
  const [blockedUrl, setBlockedUrl] = useState<string | null>(null);

  const start = useMutation({
    mutationFn: async () => {
      // Open the tab inside the click so popup blockers allow it; point it at the URL once we have it.
      const tab = window.open("about:blank", "_blank");
      try {
        const s = await api.startConsoleLogin();
        if (s.url && tab) {
          tab.opener = null;
          tab.location.href = s.url;
        } else {
          tab?.close();
          if (s.url) setBlockedUrl(s.url);
        }
        return s;
      } catch (e) {
        tab?.close();
        throw e;
      }
    },
    onSuccess: (s) => queryClient.setQueryData(LOGIN_KEY, s),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelConsoleLogin(),
    onSuccess: (s) => {
      setBlockedUrl(null);
      queryClient.setQueryData(LOGIN_KEY, s);
    },
  });

  // Signed in: re-check the connection so the badge and the Create button update.
  useEffect(() => {
    if (login?.state === "done") {
      setBlockedUrl(null);
      void api.claudeStatus(true).then((s) => queryClient.setQueryData(keys.claude, s));
      void refreshProviders();
    }
  }, [login?.state]);

  if (!login) return null;
  const waiting = active(login.state);

  return (
    <div className="card mb-4 p-4">
      <h3 className="mb-1 text-sm font-semibold">Sign in with a Claude Console account</h3>
      <p className="muted mb-3 text-sm">
        Opens platform.claude.com in a new tab. Pick the organization this app should bill, approve, and come back
        here. No key to copy; the sign-in is stored by the <code>ant</code> CLI on the server machine, not by this app.
      </p>
      {!login.available ? (
        <p className="text-sm">
          The <code>ant</code> CLI is not installed on the server machine. Put <code>ant.exe</code> in{" "}
          <code>report-dashboard/.tools/ant-&lt;version&gt;/</code> (or set <code>ANT_PATH</code>) and restart the
          backend, or paste an API key below.
        </p>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <button className="btn btn-primary" onClick={() => start.mutate()} disabled={waiting || start.isPending}>
              {waiting || start.isPending ? "Waiting for approval…" : "Sign in with Claude Console"}
            </button>
            {waiting && (
              <button className="btn" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
                Cancel
              </button>
            )}
          </div>
          {waiting && (
            <p className="muted mt-2 text-sm">
              Approve in the tab that opened (it expires after five minutes).{" "}
              {(blockedUrl ?? login.url) && (
                <a className="underline" href={blockedUrl ?? login.url!} target="_blank" rel="noreferrer noopener">
                  Open the sign-in page again
                </a>
              )}
            </p>
          )}
          {login.state === "done" && <p className="mt-2 text-sm text-green-700">Signed in. Checking the connection…</p>}
          {login.state === "failed" && login.error && <p className="mt-2 text-sm text-red-600">{login.error}</p>}
          {start.error && <p className="mt-2 text-sm text-red-600">{(start.error as Error).message}</p>}
          {keyStored && (
            <p className="muted mt-2 text-xs">A stored API key takes precedence. Disconnect it to use the sign-in.</p>
          )}
        </>
      )}
    </div>
  );
}

function ClaudeSection() {
  const { data, isLoading, isFetching } = useClaudeStatus();
  const connect = useMutation({
    mutationFn: (k: string) => api.connectClaude(k),
    onSuccess: (s) => {
      queryClient.setQueryData(keys.claude, s);
      void refreshProviders();
    },
  });
  const disconnect = useMutation({
    mutationFn: () => api.disconnectClaude(),
    onSuccess: () => refreshProviders(true),
  });

  return (
    <Section
      title="Claude"
      intro={
        <>
          Uses the Claude API, which needs a Claude Console account (platform.claude.com) with API credits: sign in
          below, or paste an API key from the Console. A claude.ai Pro, Max or Team chat subscription cannot be connected
          to a third-party app; a Team owner may be able to claim the plan's API credits for a Console organization.
        </>
      }
    >
      <div className="card mb-4 p-4">
        <div className="flex items-center gap-2">
          <Dot state={isLoading ? "loading" : data?.connected ? "ok" : "off"} />
          <strong className="mr-auto">
            {isLoading
              ? "Checking…"
              : data?.connected
                ? data.source === "server"
                  ? "Connected (server credentials)"
                  : `Connected with API key ${data.key_hint}`
                : "Not connected"}
          </strong>
          <button
            className="btn"
            onClick={() =>
              void api.claudeStatus(true).then((s) => {
                queryClient.setQueryData(keys.claude, s);
                void refreshProviders();
              })
            }
            disabled={isFetching}
          >
            Re-check
          </button>
          {data?.source === "api_key" && (
            <button className="btn btn-danger" onClick={() => disconnect.mutate()} disabled={disconnect.isPending}>
              Disconnect
            </button>
          )}
        </div>
        {data?.error && <p className="mt-2 text-sm text-red-600">{data.error}</p>}
        {data?.connected && data.source === "server" && (
          <p className="muted mt-2 text-sm">
            The backend found credentials on its machine (<code>ant auth login</code> or <code>ANTHROPIC_API_KEY</code>).
            Nothing to enter.
          </p>
        )}
      </div>

      {data && data.source !== "server" && <ConsoleSignIn keyStored={data.source === "api_key"} />}

      {data?.source !== "server" && (
        <KeyForm
          id="claude-key"
          label={data?.source === "api_key" ? "Replace Claude API key" : "Paste a Claude API key"}
          placeholder="sk-ant-…"
          onSubmit={(k) => connect.mutateAsync(k).catch(() => undefined)}
          pending={connect.isPending}
          error={connect.error}
        />
      )}
    </Section>
  );
}

// ---------------------------------------------------------------- Gemini

function GeminiSection() {
  const { data: providers, isLoading } = useProviders();
  const g = providers?.gemini;
  const connect = useMutation({
    mutationFn: (k: string) => api.connectGemini(k),
    onSuccess: () => refreshProviders(),
  });
  const disconnect = useMutation({ mutationFn: () => api.disconnectGemini(), onSuccess: () => refreshProviders(true) });
  const setModel = useMutation({ mutationFn: (m: string) => api.setGeminiModel(m), onSuccess: () => refreshProviders() });

  return (
    <Section
      title="Gemini"
      intro={
        <>
          Uses the Gemini API with a key from Google AI Studio (aistudio.google.com). Usage is billed to, or limited by,
          that key's Google project and its quota.
        </>
      }
    >
      <div className="card mb-4 p-4">
        <div className="flex items-center gap-2">
          <Dot state={isLoading ? "loading" : g?.connected ? "ok" : "off"} />
          <strong className="mr-auto">
            {isLoading ? "Checking…" : g?.connected ? `Connected with API key ${g.key_hint}` : "Not connected"}
          </strong>
          <button className="btn" onClick={() => void refreshProviders(true)}>
            Re-check
          </button>
          {g?.key_hint && (
            <button className="btn btn-danger" onClick={() => disconnect.mutate()} disabled={disconnect.isPending}>
              Disconnect
            </button>
          )}
        </div>
        {g?.error && <p className="mt-2 text-sm text-red-600">{g.error}</p>}
        {g?.connected && g.models.length > 0 && (
          <div className="mt-3 flex items-center gap-2">
            <label htmlFor="gemini-model" className="text-sm">
              Model
            </label>
            <select
              id="gemini-model"
              className="input w-auto"
              value={g.model ?? ""}
              onChange={(e) => setModel.mutate(e.target.value)}
              disabled={setModel.isPending}
            >
              {g.models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.id}
                </option>
              ))}
            </select>
            <span className="muted text-xs">Listed from your key. Pro models give the best reports.</span>
          </div>
        )}
        {setModel.error && <p className="mt-2 text-sm text-red-600">{(setModel.error as Error).message}</p>}
      </div>

      <KeyForm
        id="gemini-key"
        label={g?.key_hint ? "Replace Gemini API key" : "Paste a Gemini API key"}
        placeholder="AIza…"
        onSubmit={(k) => connect.mutateAsync(k).catch(() => undefined)}
        pending={connect.isPending}
        error={connect.error}
      />
    </Section>
  );
}

// ---------------------------------------------------------------- storage (OneDrive)

function StorageSection() {
  const { data } = useQuery({ queryKey: ["storage"], queryFn: () => api.storage(), refetchInterval: 15_000 });
  if (!data) return null;
  const state = data.error ? "off" : data.enabled && data.last_synced_at ? "ok" : data.enabled ? "loading" : "off";
  return (
    <Section
      title="Storage"
      intro={
        <>
          Dashboards are saved on this computer and copied to OneDrive a few seconds after each change. Attachments
          are stored in OneDrive. Use one computer at a time: on start, the app loads newer data from OneDrive if
          another computer saved it.
        </>
      }
    >
      <div className="card p-4 text-sm">
        <div className="mb-2 flex items-center gap-2">
          <Dot state={state} />
          <strong>
            {!data.enabled
              ? "OneDrive not connected: saved on this computer only"
              : data.last_synced_at
                ? `Saved to OneDrive ${new Date(data.last_synced_at).toLocaleString()}`
                : "Saving to OneDrive…"}
          </strong>
        </div>
        {data.error && <p className="mb-2 text-red-600">{data.error}</p>}
        {data.folder && (
          <p className="muted break-all">
            OneDrive folder: <code>{data.folder}</code>
          </p>
        )}
        <p className="muted break-all">
          Working copy: <code>{data.local_db}</code>
        </p>
        {!data.enabled && (
          <p className="muted mt-2">
            Set <code>REPORT_ONEDRIVE_DIR</code> to a folder inside OneDrive and restart the backend.
          </p>
        )}
      </div>
    </Section>
  );
}

function Section({ title, intro, children }: { title: string; intro: ReactNode; children: ReactNode }) {
  return (
    <section className="mb-8">
      <h2 className="mb-1 text-lg font-semibold">{title}</h2>
      <p className="muted mb-3 text-sm">{intro}</p>
      {children}
    </section>
  );
}

export default function Settings() {
  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="mb-2 text-2xl font-semibold">AI providers</h1>
      <p className="muted mb-6 text-sm">
        Connect Claude, Gemini or both, then choose which one generates reports. Keys stay on the server.
      </p>
      <ProviderPicker />
      <ClaudeSection />
      <GeminiSection />
      <StorageSection />
    </div>
  );
}
