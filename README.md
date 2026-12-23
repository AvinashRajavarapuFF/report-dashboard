# Report Dashboard

An app that runs on your own computer. It turns each Platts Oilgram Price Report (OPR) into a dashboard for traders:
key prices, the most important stories, quotes, spreads, charts and a glossary. Any dashboard can be saved as an Excel
file.

## Can other people try it?

Yes. The code is private on GitHub, so the owner has to invite each person first:

1. On GitHub, open the repository, then **Settings → Collaborators → Add people**, and enter the person's GitHub
   username.
2. The person accepts the invitation from their email.
3. They follow **Set up** below.

The reports themselves are not on GitHub. Each person downloads their own copies with the steps below. That needs
the company network (or VPN), because the reports come from the company's Platts portal. Platts content is licensed
for internal use only.

## What you need

- A Windows computer (Mac and Linux work too, with small changes to the commands)
- **Python** 3.11 or newer: [python.org](https://www.python.org/downloads/)
- **Node.js** 20 or newer: [nodejs.org](https://nodejs.org/)
- **Git**: [git-scm.com](https://git-scm.com/)
- **Claude Code**, signed in (in VS Code or the terminal): it reads each report and writes the dashboard text
- The company network or VPN

## Set up (once)

Open PowerShell and run these lines one block at a time. Use a folder with a short path, such as `C:\code`: Windows
cannot handle very long file paths, and some of the app's add-ons have long file names.

```powershell
mkdir C:\code -Force; cd C:\code
git clone https://github.com/AvinashRajavarapuFF/report-dashboard.git
cd report-dashboard

# the app's own copy of Python and its add-ons
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd ..

# the app's screens
cd frontend
npm install
npm run build
cd ..
```

## Add report days

1. Open the `report-dashboard` folder in Claude Code.
2. Type **/add-opr** (or ask in your own words, for example "add the OPR for 22 December" or "add OPRs from 15 to 22
   December").
3. Claude Code then:
   - asks which day you want, or which range of days (one date is fine);
   - downloads those reports from the Platts portal and saves them in your OneDrive, in `ReportDashboard\OPR` (or on
     this computer if OneDrive is not set up);
   - reads the prices, writes the story summaries, and saves the dashboards in the app;
   - opens the app in your browser.

Adding one day takes a few minutes. If a day has no report (a weekend or a holiday), Claude Code tells you.

## Use the app

The first time you open the app, a short tour shows you around. Click **Next** to go on, or **Skip** to close it. The
**Tour** button at the top shows it again.

- **Home page:** one card per report day, newest first. Click a card to open its dashboard.
- **Dashboard:** jump to any part with the links under the title. **Export to Excel** saves the dashboard as an Excel
  file. **Open OPR PDF** shows the original report.

To start the app again later (for example after a restart), run this in the `report-dashboard` folder:

```powershell
backend\.venv\Scripts\python.exe opr\open_app.py
```

It opens the app at http://127.0.0.1:8000. To stop the app: `backend\.venv\Scripts\python.exe opr\open_app.py --stop`.

## Where the instructions for making OPR dashboards are

| What | Where in this folder |
|---|---|
| The steps Claude Code follows when you type /add-opr | [.claude/skills/add-opr/SKILL.md](.claude/skills/add-opr/SKILL.md) |
| The rules for what goes into a dashboard (which sections to use or leave out, exact quotes and numbers) | [.claude/skills/add-opr/references/articles.md](.claude/skills/add-opr/references/articles.md) |
| The small programs that download, read, check and save the reports (each explains itself at the top) | [opr/](opr/) |
| Which prices, tiles, spreads and charts each dashboard shows | [opr/layout/](opr/layout/) |
| How the app works inside (for developers) | [docs/how-it-works.md](docs/how-it-works.md) |

## Where your files are kept

| What | Where |
|---|---|
| Downloaded reports and their dashboard files | OneDrive: `ReportDashboard\OPR` (or `%LOCALAPPDATA%\ReportDashboard\OPR` without OneDrive) |
| The app's saved dashboards | On this computer (`%LOCALAPPDATA%\ReportDashboard`), with a copy saved to OneDrive (`ReportDashboard`) a few seconds after each change |
| Excel files | Your Downloads folder, or OneDrive `ReportDashboard\exports` |

Use the app on one computer at a time: the copy saved last wins.

## What is never put on GitHub

Reports (PDFs), the dashboard files made from them, Excel files, the app's saved data, and passwords or keys. The
`opr/layout` files are on GitHub: they list price names and codes, with no prices.

## Other dashboards (optional)

**New dashboard** on the home page builds a report from your own files (Excel, CSV, PDF and more). It needs a Claude
or Gemini API key, which you add under **Settings**. See [docs/how-it-works.md](docs/how-it-works.md).
