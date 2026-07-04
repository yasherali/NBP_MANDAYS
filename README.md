# NBP Mandays — Executive Dashboard

A live, auto-refreshing executive dashboard for `NBP_Mandays_-_Tracker.xlsx`. It reads the
**Mandays**, **Targets**, and **Billing** sheets directly from the workbook — every KPI, chart,
and table on the page is computed from the file, nothing is hardcoded. Save the workbook in
Excel and the dashboard updates itself within a few seconds, no browser refresh needed.

## What it reads from your workbook

| Sheet | Used for |
|---|---|
| `Mandays` | The task/effort register (one row per item) → the Reports table and task counts |
| `Targets` | Per-area Yearly/Monthly targets, MTD & YTD Billed/Approved/Remaining → KPI cards, gauge, most charts |
| `Billing` | Jan–Dec billed days per stream → monthly line, heatmap, trend, stacked chart |

New rows added to any of these sheets are picked up automatically on the next save — nothing
about row counts or specific project names is hardcoded. Column headers are read from row 1 of
each sheet at load time.

Existing Excel formulas (e.g. `Remaining`, `Monthly Target`, `YTD Approved`) are trusted as-is —
the reader uses `data_only=True`, i.e. whatever Excel itself last calculated and cached when you
saved the file. This is why keeping the file open and saving from Excel (not just editing a copy)
matters — Excel recalculates the formulas before the save completes.

## Setup

```bash
cd project
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000**.

By default the app watches `dashboard.xlsx` in the project root (a copy of your tracker is
already placed there). To point it at a different file/path instead:

```bash
# macOS/Linux
export XLSX_PATH="/path/to/NBP_Mandays_-_Tracker.xlsx"
python app.py

# Windows (PowerShell)
$env:XLSX_PATH="C:\path\to\NBP_Mandays_-_Tracker.xlsx"
python app.py
```

Keep that same file open in Excel while you work — every `Ctrl+S` triggers a reload.

## How the live-refresh works

- `services/watcher.py` runs a `watchdog` filesystem observer on the workbook's folder, plus a
  3-second mtime-polling safety net (some setups — network drives, certain sync tools — don't
  always deliver filesystem events reliably).
- On change it re-parses the workbook and bumps an in-memory version counter.
- The browser polls `GET /api/status` every 4 seconds (`static/js/api.js`). When the version
  number goes up, it fetches `GET /api/data` and every widget on the page re-renders in place —
  KPI counters animate to the new numbers, charts transition, the task table reloads, and a toast
  confirms the refresh. No page reload occurs.
- The bell icon replays the rule-based notifications (target achieved, target at risk, etc.)
  computed fresh from the current data.

## Filters

The filter bar (Area, Responsible, Sprint, Month, Quarter) re-runs the same render pipeline the
live-refresh loop uses, entirely client-side, against the last payload fetched — so filtering is
instant and doesn't need a round trip to the server. Area/Responsible filter the per-stream KPI
and chart data; Sprint filters the task Reports table; Month/Quarter narrow the monthly billing
charts (line, heatmap, trend, stacked) to that window.

## Project layout

```
project/
├── app.py                  # Flask app + routes (/, /api/data, /api/status, /api/reload)
├── dashboard.xlsx           # Your workbook (or set XLSX_PATH to point elsewhere)
├── requirements.txt
├── services/
│   ├── excel_reader.py      # Sheet → JSON payload (KPIs, streams, billing, tasks, insights)
│   └── watcher.py           # Filesystem watcher + in-memory versioned data store
├── templates/
│   └── index.html           # Page layout (sidebar, topbar, KPI/chart/table sections)
└── static/
    ├── css/style.css        # Design system: glassmorphism, dark/light theme, tokens
    └── js/
        ├── api.js           # Polling + fetch layer
        ├── charts.js         # Chart.js instances + update functions + heatmap
        └── dashboard.js      # KPI cards, filters, theme, insights, table, toasts
```

## Notes & design decisions

- **Theme**: dark by default (glassmorphism navy), toggle to light — preference saved in
  `localStorage` per the brief.
- **AI Insights** are rule-based (best/worst area, % to target, areas behind schedule, etc.),
  computed server-side in `excel_reader.py` from the real numbers — no external LLM call, so it
  works fully offline and never invents a figure not present in the workbook.
- **Export**: the Reports table uses DataTables Buttons for CSV / Excel / PDF / Print. For a
  full-page PDF/PNG of the dashboard itself, use your browser's print dialog (styled for print via
  `@media print`-friendly card layout) or a screenshot tool.
- **Responsible/Sprint filters**: the workbook doesn't store a `Responsible` column on individual
  Mandays tasks (it's only on the Targets/per-area summary), so the Responsible filter narrows by
  that person's area(s) rather than by task row — this matches how the workbook itself models the
  relationship instead of inventing a column that isn't there.
