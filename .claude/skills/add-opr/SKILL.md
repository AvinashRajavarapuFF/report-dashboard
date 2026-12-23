---
name: add-opr
description: Add Platts Oilgram Price Report (OPR) dashboards to the local Report Dashboard app for one date or a date range. Use when the user asks to add, fetch, build, refresh or open OPR dashboards ("add the OPR for Dec 22", "add OPRs from Dec 15 to Dec 22", "add the latest OPR", "/add-opr"). Downloads the PDFs from the Platts portal into the user's OneDrive (or local) OPR folder, reads prices and writes the articles by the OPR content rules, saves the dashboards in the app's local database, and opens the app in the browser.
---

# Add OPR dashboards

You build one trader dashboard per Platts Oilgram Price Report issue, from the PDF only. The app makes no AI calls:
you (Claude Code) write the articles; the tools in `opr/` do the rest. Work from the repo root.

**Python:** `backend\.venv\Scripts\python.exe` on Windows, `backend/.venv/bin/python` on macOS/Linux. Below it is
written `py`.

## 0. First run on this computer (check once)

- `py -c "import pypdf, fastapi"` works. If not, set up the backend:
  `cd backend; python -m venv .venv; .venv\Scripts\python.exe -m pip install -e ".[dev]"`
  (or `uv venv .venv` and `uv pip install -e ".[dev]" --python .venv`).
- `frontend/dist/index.html` exists. If not: `cd frontend; npm install; npm run build`.
- Tell the user where the OPR files will be kept: the folder printed as `OPR folder:` by the fetch step
  (OneDrive `ReportDashboard\OPR` when OneDrive is on this computer, else `%LOCALAPPDATA%\ReportDashboard\OPR`).

## 1. Ask which issues

If the user did not give dates, ask with AskUserQuestion:
"Which OPR issues should I add?". Offer "The latest issue (Recommended)" and "Last 5 issues"; the user can type one
date or a range in "Other". Accept 2026-12-22, Dec 22, "Dec 15 to 22", "15-22 December" and similar; turn them into
YYYY-MM-DD (this year unless said otherwise). One date = one issue; a range = every issue from the first date to the
last. If a range is longer than 62 days, ask the user to split it.

## 2. Fetch the PDFs

`py opr/fetch.py <date>` or `py opr/fetch.py <first> <last>` or `py opr/fetch.py --latest`

- Read the last lines: `NEW:` dates to build, `ALREADY ADDED:` dates already in the app, `NOT FOUND:` weekdays
  with no issue (holidays).
- If everything asked for is already added, ask whether to open the app (go to step 5) or rebuild them
  (run fetch again with `--force`, then continue).
- "Could not reach the Platts portal": tell the user they need the company network or VPN, and stop.

## 3. Build each new issue (oldest first)

a. **Prices:** `py opr/prices.py <date>`. Read the notes (NA rows, renamed contract months, changes printed without a
   sign); mention anything unusual in your report. Exit code 1 with `MISSING` codes means Platts changed a price
   table: skip that date and tell the user (a maintainer must update `opr/layout/`).

b. **Articles:** `py opr/pdf_text.py <date>` prints the page-text file, the sections with their pages, which sections
   to leave out, and the last page to read. Then write two files exactly as
   [references/articles.md](references/articles.md) says (read it first, every time):
   - `<OPR folder>/_build/data/text_<date>.json`: articles, charts, glossary
   - `<OPR folder>/_build/curtext_<date>.json`: home-page lines, Snapshot lead, watch-list

   With more than one new date, give each date to its own subagent (Agent tool, general-purpose), at most 4 at a
   time. Brief each with: the date, the repo path, the page-text file path, the two output paths, "read and follow
   .claude/skills/add-opr/references/articles.md", "run `py opr/check.py <date>` until it prints OK", and "report
   article/quote/chart counts and anything in the PDF that looks wrong or contradictory". Do not also write the same
   date yourself; wait for the subagents.

c. **Check:** `py opr/check.py <date>` must print `OK`. Fix every ERROR (copy quotes exactly from the page text; remove
   articles from left-out sections). Look at each WARN and fix it when it points at a real problem.

## 4. Finish

`py opr/finish.py <date> [<date> ...]` checks again, writes the dashboard settings (`cur_<date>.json`: tiles,
spreads, curves; contract months roll by themselves) and lists each issue in the manifest. It prints `READY:` and
`NOT READY:`. Fix and rerun for any date not ready.

## 5. Save in the app and open it

`py opr/open_app.py --date <newest ready date>` (add `--date` once per date to check they are all there).
It imports the new issues into the app's local database (the app saves a copy to OneDrive by itself), starts the app
if it is not running, and opens `http://127.0.0.1:8000/opr/<date>` in the browser. Give the user that link.
The first time the app opens it shows a short tour; the user can skip it.

## 6. Report to the user, in plain words

Per issue: volume/issue number, number of articles, and anything they should know: prices printed NA, contract
months that rolled, numbers that contradict each other inside the PDF (state both, keep what is printed). Then the
link. Keep it short; no file dumps.

## Rules

- Content comes only from the PDF. Never invent or "correct" a number; quote people word for word.
- Leave out Gas Liquids, Marine Fuel, Resid, Feedstocks and Subscriber Notes. There is no Price tables section; prices
  feed the Snapshot, spreads, curves and Analytics only.
- The PDFs and every file in the OPR folder are licensed Platts content: internal use only. Never add them to git,
  never paste them into other services. They live in the OPR folder, not in this repo.
- Do not edit `opr/layout/*.json` or the tools to make an issue pass; report the problem instead.
