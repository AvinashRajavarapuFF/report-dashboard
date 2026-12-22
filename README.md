# Report Dashboard

A local web app for trader dashboards:

- **Platts OPR dashboards:** one dashboard per Oilgram Price Report issue, with prices, impact board, analytics, market
  voices, every report section and a glossary. Each exports to a formatted Excel workbook.
- **Generated dashboards:** upload files, describe what you want to know, and Claude (or Gemini) builds an editable
  report. The report is a structured spec (datasets, assumptions, formulas, widgets), and every edit recomputes in the
  browser.

Data is stored in a local SQLite database, and a copy is saved automatically to OneDrive.

## Quick start (Windows, from a fresh clone)

Needs Python 3.11+ (or [uv](https://docs.astral.sh/uv/)) and Node 20+.

```powershell
git clone https://github.com/<owner>/report-dashboard.git
cd report-dashboard

# 1. backend
cd backend
python -m venv .venv                                   # or: uv venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"  # or: uv pip install -e ".[dev]" --python .venv
cd ..

# 2. frontend (build once; the backend serves it)
cd frontend
npm install
npm run build
cd ..

# 3. run
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000.

To list OPR dashboards, the app needs the OPR build folder, which is **not in this repo** (it holds licensed Platts
content). Put it next to the repo as `..\OPR-dashboards` (`_build\manifest.json`, `_build\cur_*.json`,
`_build\data\*.json`, `pdf\*.pdf`), or point `REPORT_OPR_SOURCE` at it. Without it the app still runs and lists no OPRs.

### Settings (environment variables, all optional)

| Variable | Default | Purpose |
|---|---|---|
| `REPORT_DATA_DIR` | `%LOCALAPPDATA%\ReportDashboard` | Live database and `secret.key` (turns OneDrive off when set) |
| `REPORT_ONEDRIVE_DIR` | `<OneDrive>\ReportDashboard` (auto-detected) | Snapshot, uploads and exports folder; `off` disables |
| `REPORT_SYNC_INTERVAL` | `5` | Seconds between OneDrive snapshot checks |
| `REPORT_OPR_SOURCE` | `..\OPR-dashboards` | OPR build folder |
| `ANTHROPIC_API_KEY` | none | Claude key (can also be entered in Settings) |

## How it works

```
Browser (React + Vite, ECharts)                FastAPI backend (Python)
  Home: OPR cards + other dashboards  <-->  /api/oprs, /api/dashboards, /api/storage
  /opr/<date>: OPR page in an iframe   <--   /api/oprs/<date>/view  (template + that issue's data)
  Export dialog                        -->   /api/oprs/<date>/export -> openpyxl workbook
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
   - If the OPR build folder changed, it imports the folder: each issue's text, prices and dashboard config become
     one row in `oprs`, and the PDF is copied to `uploads\opr`.
2. **Opening an OPR:** the backend fills `app/opr_template.html` with that issue's data, and the React page shows it
   full width. The page's **Export to Excel** button asks the React page (via `postMessage`) to open the Export dialog.
3. **Export:** `app/services/opr_excel.py` lays out one sheet per dashboard tab, fits column widths and row heights to
   the text, and returns the file. It can also save it to `OneDrive\ReportDashboard\exports` without overwriting.
4. **Saving:** a background thread notices database changes (`PRAGMA data_version`) and writes a consistent snapshot
   to OneDrive (SQLite backup API, temp file, rename).

## What is deliberately not in git

These are listed in `.gitignore`:

- Databases (`*.db`), `secret.key`, `.env`
- `backend/data/`, uploads and exports
- PDFs and Excel/CSV files
- OPR build data (`cur_*`, `text_*`, `prices_*`)
- `backend/scripts/seed_platts.py`, which embeds Platts report content
- Virtual environments, `node_modules`, `frontend/dist`
- `.tools/` (portable Node, `ant`)

API keys are stored encrypted in the local database, never in the code.

## Run (development, hot reload)

Backend (Python 3.11+):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Frontend (Node 20+), in a second terminal:

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173 (proxies /api to :8000)
```

Production: `npm run build`, then run only uvicorn; FastAPI serves `frontend/dist` on the same origin.

## Connect Claude

The app uses the Claude API (a Claude Console account; a claude.ai Pro/Max subscription cannot be connected). Either:

- open **Settings** and click **Sign in with Claude Console**. The server runs `ant auth login --no-browser`, the
  Console authorize page opens in a new tab, and after you approve, `ant` stores the sign-in in its own store
  (`%APPDATA%\Anthropic`); the app never sees the token. Works only from a browser on the server machine (the
  callback is on its localhost). `ant` is looked up in `ANT_PATH`, then `.tools/ant-*/`, then `PATH`
  (a portable v2.17.0 is in `.tools/ant-v2.17.0/`). Sign out with `ant auth logout`; or
- on the server machine run `ant auth login` (or set `ANTHROPIC_API_KEY`) before starting uvicorn, or
- open **Settings** in the app and paste an API key. It is stored encrypted (key file `%LOCALAPPDATA%\ReportDashboard\secret.key`) and never returned to the browser.

### Gemini (optional second provider)

In **Settings → Gemini**, paste a Gemini API key from Google AI Studio. The app lists the text models the key can
use (best first; change it in the Model menu), and **Generate reports with** picks Claude or Gemini for new
dashboards, Regenerate and Refresh narrative. Gemini gets the same system prompt and brief, a JSON schema for the
ReportSpec (plain JSON mode if a model rejects the schema), then the same validation and one repair round. The key is
stored encrypted like the Claude key. Code: `backend/app/services/gemini.py`, `services/providers.py`.

## Storage (OneDrive)

| What | Where |
|---|---|
| Live database, `secret.key` | `%LOCALAPPDATA%\ReportDashboard` (local disk; `REPORT_DATA_DIR` overrides) |
| Database snapshot + `sync.json`, attachments (`uploads/`) | `<OneDrive>\ReportDashboard` (`REPORT_ONEDRIVE_DIR` overrides, `off` disables) |
| Previous local copies of the database | `%LOCALAPPDATA%\ReportDashboard\backups` (last 10) |

The live SQLite file is never inside OneDrive: the sync client would upload it half-written. Instead the backend
copies a consistent snapshot (SQLite backup API, temp file, rename) to OneDrive a few seconds after each change
(`REPORT_SYNC_INTERVAL`, default 5 s) and on shutdown. On start, if the OneDrive snapshot was written by another
computer since this one last saw it, the local database is backed up and the snapshot is loaded. Use one computer at
a time; two running at once means the last one to save wins. API keys are not synced (enter them again on another
computer). Settings → Storage shows the folder and the last save. Code: `backend/app/services/onedrive.py`.

First run after upgrading: `backend/data` (old layout) is copied into the new places and left untouched; delete it
once the app shows your dashboards.

## Platts OPR dashboards

The home page lists one trader dashboard per Oilgram Price Report issue (from 15 Dec 2026). Each opens the same page as
`OPR-dashboards/OPR_<date>.html` (Dashboard + Glossary tabs, jump bar, Snapshot … Refinery updates), full width.

Not shown:
- the Gas Liquids, Marine Fuel, Resid and Feedstocks sections (`EXCLUDED_SECTIONS` in `services/opr.py` and in the
  template)
- a Price tables section

The printed prices are still loaded, because the Snapshot tiles, spreads, curves and Analytics read from them.

- Source: `OPR-dashboards/_build` (`manifest.json`, `cur_<date>.json`, `data/text_<date>.json`,
  `data/prices_<date>.json`, `template.html`) and `OPR-dashboards/pdf`. Override with `REPORT_OPR_SOURCE`.
- At startup the backend imports that folder into the `oprs` table, but only when its files changed
  (`backend/app/services/opr.py`). To add an issue, add its files and a manifest entry, run `build.ps1` for the HTML
  copy, and restart the app.
- Portal PDFs come from `https://qh-apps.corp.hertshtengroup.com/platts/api/reports?startDate=…&endDate=…`. The portal
  files an issue on its release day, one day after the issue date.
- **Export to Excel** (top-right of the OPR page) opens **Download Excel** / **Save to OneDrive**. The workbook has one
  sheet per dashboard tab in the same order: Snapshot (KPI tiles, lead, watch-list), Impact board, Analytics (tables with
  their charts beside them), Market voices, OPR flow, one sheet per report section (article cards) and Glossary. Column widths and row heights fit the text; numbers stay numbers; day changes show ▲/▼ in
  green/red; stories link to their article cards (`backend/app/services/opr_excel.py`,
  `POST /api/oprs/{date}/export`).

Licensed Platts content: internal use only, do not redistribute.

## Export to Excel (other dashboards)

**Export** on a dashboard opens a dialog with **Download Excel** and **Save to OneDrive**. Both first save pending
edits, then export that saved version (the backend refuses values computed for an older version). The workbook:
Contents (summary, requirement, layout with links to each sheet, attachments, sources, warnings), KPIs, Assumptions,
Narrative (current numbers), one sheet per chart (plotted data + native Excel chart) and per table (all rows, filtered
and sorted), one per dataset (Excel table, computed columns included) and Columns (data dictionary). Cells hold values;
formulas are listed as text. Save to OneDrive writes a new dated file to `<OneDrive>\ReportDashboard\exports` (temp
file + rename, never overwrites). The browser computes the values (`frontend/src/lib/exportModel.ts`); the backend
lays out the workbook (`backend/app/services/excel.py`, `POST /api/dashboards/{id}/export`).

## Tests

```powershell
cd backend;  .\.venv\Scripts\python.exe -m pytest -q     # API + validator; Claude is mocked, no tokens spent
cd frontend; npm test                                       # formula engine, recompute, editor/autosave
```

`shared/formula-cases.json` is run by both suites, so the Python validator and the TypeScript evaluator accept the same grammar.

## Layout

- `backend/app/services/claude.py`: Claude calls (`claude-opus-5-5`, streaming, structured output, effort high/low, refusal fallbacks)
- `backend/app/services/jobs.py`: background generation, one repair round, SSE event bus
- `backend/app/services/validate.py`, `formula.py`: semantic validation (ids, references, formula grammar, cycles)
- `backend/app/prompts/report_system.md`: default system prompt
- `frontend/src/lib/formula.ts`, `compute.ts`: formula engine and memoized recompute
- `frontend/src/store/editor.ts`: working spec, undo/redo (immer patches); `hooks/useAutosave.ts`: debounced save with version checks
