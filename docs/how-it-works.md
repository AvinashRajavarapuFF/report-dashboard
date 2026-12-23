# How it works (for developers)

The [README](../README.md) is for people who use the app. This page covers the design, settings and code.

## Architecture

```
Browser (React + Vite, ECharts)                FastAPI backend (Python)
  Home: OPR cards + other dashboards  <-->  /api/oprs, /api/dashboards, /api/storage
  /opr/<date>: OPR page in an iframe   <--   /api/oprs/<date>/view  (template + that issue's data)
  Export dialog                        -->   /api/oprs/<date>/export -> openpyxl workbook
  First-run tour (components/Tour.tsx)
  Generated dashboards: formula engine       /api/dashboards/* -> Claude / Gemini job, validation
        recompute in the browser                      |
                                                       v
                         SQLite (WAL) in %LOCALAPPDATA%\ReportDashboard\app.db
                                                       |  snapshot a few seconds after each change
                                                       v
                         OneDrive\ReportDashboard\  app.db + sync.json, uploads\, exports\
```

1. **Startup:**
   - If OneDrive holds a newer snapshot (saved by another computer), the app backs up the local database and loads
     that snapshot.
   - It runs database migrations.
   - If the OPR folder changed since the last import, it imports it: each issue's text, prices and dashboard
     settings become one row in `oprs`, and the PDF is copied to `uploads\opr`.
2. **Opening an OPR:** the backend fills `app/opr_template.html` with that issue's data, and the React page shows it
   full width. The page's **Export to Excel** button asks the React page (via `postMessage`) to open the Export dialog.
3. **Export:** `app/services/opr_excel.py` lays out one sheet per dashboard tab, fits column widths and row heights to
   the text, and returns the file. It can also save it to `OneDrive\ReportDashboard\exports` without overwriting.
4. **Saving:** a background thread notices database changes (`PRAGMA data_version`) and writes a consistent snapshot
   to OneDrive (SQLite backup API, temp file, rename).

## Platts OPR dashboards

One dashboard per Oilgram Price Report issue, built from the PDF only. The app makes no AI calls for them.

### The OPR folder

Licensed files, never in git. Location (`backend/app/opr_paths.py`, shared by the app and the tools), first match:
`REPORT_OPR_SOURCE`; `..\OPR-dashboards` next to the repo if it exists (the original setup);
`<OneDrive>\ReportDashboard\OPR`; `%LOCALAPPDATA%\ReportDashboard\OPR`.

```
pdf/OPR_<date>.pdf
_build/manifest.json             issues to show: date, dateLabel, volume, issue, file names
_build/data/prices_<date>.json   printed price tables (opr/prices.py)
_build/diff_<date>.json          crude differentials (opr/prices.py)
_build/data/text_<date>.json     articles, charts, glossary (written by Claude Code, add-opr skill)
_build/curtext_<date>.json       home-page lines, Snapshot lead, watch-list (same)
_build/cur_<date>.json           dashboard settings: tiles, spreads, curves + the two files above (opr/make_cur.py)
```

Parsed PDF text is cached in `%LOCALAPPDATA%\ReportDashboard\opr-cache` (local only; delete any time).

### Adding issues: the add-opr skill and the tools

`.claude/skills/add-opr/SKILL.md` is the procedure Claude Code follows; `references/articles.md` holds the content
rules and file formats for the articles. Each tool in `opr/` documents itself at the top; run them with the backend's
Python (`backend\.venv\Scripts\python.exe`, which has pypdf).

| Step | Tool | What it does |
|---|---|---|
| 1 | `opr/fetch.py <date> [<last>]` or `--latest` | Lists the portal's reports (`https://qh-apps.corp.hertshtengroup.com/platts/api/reports`), downloads each PDF once (cached by portal file), reads the page-1 issue line, saves `pdf/OPR_<issue date>.pdf`. The portal's release date is not always the issue date. |
| 2 | `opr/prices.py <date>` | Reads every price by its Platts code using `opr/layout/prices_layout.json`. Reports NA rows, renamed contract months, unsigned changes; exits 1 on a missing code. |
| 3 | `opr/pdf_text.py <date>` | Page text for Claude Code plus the section map (what to leave out, where Subscriber Notes starts). |
| 4 | `opr/check.py <date>` | Checks the article files: format, issue number, left-out sections, pages, quotes word for word (across page breaks and "continued on page" jumps), only `<b>` tags in HTML text, numbers printed in the PDF (warning). |
| 5 | `opr/finish.py <dates>` | check, then `make_cur.py` (dashboard settings from `opr/layout/cur_layout.json`), then the manifest entry. |
| 6 | `opr/open_app.py [--date D]` | Running app: `POST /api/oprs/reload`. Not running: starts uvicorn detached (PID in `%LOCALAPPDATA%\ReportDashboard\app.pid`, log in `app.log`); startup imports the folder. Opens the browser. `--stop` stops it. |

**Layouts (`opr/layout/`, no prices, in git).** `prices_layout.json` lists the 85 tables / 810 rows read from each
issue: names (with `{date}`), Platts codes, units, the label printed in the reference issue (to follow contract-month
renames), and how to rebuild each note from the new PDF. Rebuild it with `compile_layout.py` only if Platts changes
its tables. `cur_layout.json` says what the dashboard shows. A futures price is "the n-th month listed" (`rx` +
`n`), so contracts roll by themselves; `sameMonth` spreads (cracks) put every futures leg on the latest front month
among them; labels take `{m}`, `{m0}`, `{m1}`, `{day}` from the rows chosen.

**Not shown:** the Gas Liquids, Marine Fuel, Resid and Feedstocks sections (`EXCLUDED_SECTIONS` in
`services/opr.py` and in the template) and any Price tables section. The printed prices are still loaded, because the
Snapshot tiles, spreads, curves and Analytics read from them.

**Excel export** (top-right of the OPR page): **Download Excel** / **Save to OneDrive**. One sheet per dashboard tab in
the same order: Snapshot, Impact board, Analytics (tables with their charts beside them), Market voices, OPR flow, one
sheet per report section (article cards) and Glossary. Column widths and row heights fit the text; numbers stay
numbers; day changes show ▲/▼ in green/red (`backend/app/services/opr_excel.py`, `POST /api/oprs/{date}/export`).

## First-run tour

`frontend/src/components/Tour.tsx` dims the page and highlights one element per step. The Home tour runs once the OPR
list has loaded; the OPR tour runs when an OPR page has loaded (it highlights elements inside the same-origin iframe).
Seen state is in `localStorage` (`tour:v1:home`, `tour:v1:opr`): Done marks that tour seen, Skip marks all of them. The
header's **Tour** button replays the current page's tour (`store/tour.ts`). Esc skips, → goes to the next step.

## Settings (environment variables, all optional)

| Variable | Default | Purpose |
|---|---|---|
| `REPORT_DATA_DIR` | `%LOCALAPPDATA%\ReportDashboard` | Live database and `secret.key` (turns OneDrive off when set) |
| `REPORT_ONEDRIVE_DIR` | `<OneDrive>\ReportDashboard` (auto-detected) | Snapshot, uploads and exports folder; `off` disables |
| `REPORT_SYNC_INTERVAL` | `5` | Seconds between OneDrive snapshot checks |
| `REPORT_OPR_SOURCE` | see "The OPR folder" | OPR folder |
| `REPORT_PORT` | `8000` | Port used by `opr/open_app.py` |
| `ANTHROPIC_API_KEY` | none | Claude key for generated dashboards (can also be entered in Settings) |

## Storage (OneDrive)

| What | Where |
|---|---|
| Live database, `secret.key` | `%LOCALAPPDATA%\ReportDashboard` (local disk; `REPORT_DATA_DIR` overrides) |
| Database snapshot + `sync.json`, attachments (`uploads/`) | `<OneDrive>\ReportDashboard` (`REPORT_ONEDRIVE_DIR` overrides, `off` disables) |
| OPR folder | see above |
| Previous local copies of the database | `%LOCALAPPDATA%\ReportDashboard\backups` (last 10) |

The live SQLite file is never inside OneDrive: the sync client would upload it half-written. Instead the backend
copies a consistent snapshot (SQLite backup API, temp file, rename) to OneDrive a few seconds after each change
(`REPORT_SYNC_INTERVAL`, default 5 s) and on shutdown. On start, if the OneDrive snapshot was written by another
computer since this one last saw it, the local database is backed up and the snapshot is loaded. Use one computer at
a time; two running at once means the last one to save wins. API keys are not synced (enter them again on another
computer). Settings → Storage shows the folder and the last save. Code: `backend/app/services/onedrive.py`.

First run after upgrading: `backend/data` (old layout) is copied into the new places and left untouched; delete it
once the app shows your dashboards.

## Generated dashboards (Claude or Gemini)

Upload files, describe what you want to know, and Claude (or Gemini) builds an editable report. The report is a
structured spec (datasets, assumptions, formulas, widgets), and every edit recomputes in the browser.

**Connect Claude.** The app uses the Claude API (a Claude Console account; a claude.ai Pro/Max subscription cannot be
connected). Either:

- open **Settings** and click **Sign in with Claude Console**. The server runs `ant auth login --no-browser`, the
  Console authorize page opens in a new tab, and after you approve, `ant` stores the sign-in in its own store
  (`%APPDATA%\Anthropic`); the app never sees the token. Works only from a browser on the server machine (the
  callback is on its localhost). `ant` is looked up in `ANT_PATH`, then `.tools/ant-*/`, then `PATH`. Sign out with
  `ant auth logout`; or
- on the server machine run `ant auth login` (or set `ANTHROPIC_API_KEY`) before starting uvicorn, or
- open **Settings** in the app and paste an API key. It is stored encrypted (key file
  `%LOCALAPPDATA%\ReportDashboard\secret.key`) and never returned to the browser.

**Gemini (optional).** In **Settings → Gemini**, paste a Gemini API key from Google AI Studio. The app lists the text
models the key can use, and **Generate reports with** picks Claude or Gemini for new dashboards, Regenerate and
Refresh narrative. Gemini gets the same system prompt and brief, a JSON schema for the ReportSpec, then the same
validation and one repair round. Code: `backend/app/services/gemini.py`, `services/providers.py`.

**Export to Excel.** **Export** on a dashboard opens **Download Excel** / **Save to OneDrive**. Both first save pending
edits, then export that saved version. The workbook: Contents, KPIs, Assumptions, Narrative, one sheet per chart
(plotted data + native Excel chart) and per table, one per dataset (Excel table, computed columns included) and
Columns (data dictionary). The browser computes the values (`frontend/src/lib/exportModel.ts`); the backend lays out
the workbook (`backend/app/services/excel.py`, `POST /api/dashboards/{id}/export`).

## Run in development (hot reload)

```powershell
cd backend;  .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
cd frontend; npm run dev        # http://localhost:5173 (proxies /api to :8000)
```

Production: `npm run build`, then run only uvicorn; FastAPI serves `frontend/dist` on the same origin.

## Tests

```powershell
cd backend;  .\.venv\Scripts\python.exe -m pytest -q     # API, validator, OPR tools; Claude is mocked, no tokens spent
cd frontend; npm test                                       # formula engine, recompute, editor/autosave, tour
```

`shared/formula-cases.json` is run by both suites, so the Python validator and the TypeScript evaluator accept the
same grammar. `backend/tests/test_opr.py` also uses the real OPR folder when it exists (skipped otherwise).

## Code map

- `backend/app/services/opr.py`, `opr_excel.py`, `app/opr_paths.py`, `app/opr_template.html`: OPR import, page, Excel
- `opr/`: OPR tools (fetch, prices, text, check, settings, finish, open the app) and `opr/layout/`
- `.claude/skills/add-opr/`: the procedure and content rules Claude Code follows to add OPR issues
- `backend/app/services/claude.py`: Claude calls (`claude-opus-5-5`, streaming, structured output, refusal fallbacks)
- `backend/app/services/jobs.py`: background generation, one repair round, SSE event bus
- `backend/app/services/validate.py`, `formula.py`: semantic validation (ids, references, formula grammar, cycles)
- `backend/app/prompts/report_system.md`: default system prompt
- `frontend/src/lib/formula.ts`, `compute.ts`: formula engine and memoized recompute
- `frontend/src/store/editor.ts`: working spec, undo/redo (immer patches); `hooks/useAutosave.ts`: debounced save
- `frontend/src/components/Tour.tsx`, `lib/tour.ts`, `store/tour.ts`: first-run tour

## What is deliberately not in git

Listed in `.gitignore`: databases (`*.db`), `secret.key`, `.env`; `backend/data/`, uploads and exports; PDFs and
Excel/CSV files; OPR folder files (`cur_<date>`, `text_<date>`, `prices_<date>`, `diff_<date>`); the OPR text cache;
`backend/scripts/seed_platts.py` (embeds Platts report content); virtual environments, `node_modules`,
`frontend/dist`; `.tools/`; `.claude/` except `.claude/skills/`. `opr/layout/` is in git: it holds table and row names
and Platts codes, no prices. Licensed Platts content: internal use only, do not redistribute.
