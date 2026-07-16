"""
excel_reader.py
----------------
Reads the NBP Mandays Tracker workbook and converts it into a single JSON-ready
dict that the frontend consumes. Nothing about sheet layout is hardcoded beyond
the column headers that already exist in the workbook (read dynamically from
row 1 of each sheet), so new rows in Mandays/Targets/Billing are picked up
automatically on the next reload.

Sheets expected (auto-detected, not assumed to be in this order):
  - Mandays  : one row per task/effort (raw data)
  - Targets  : one row per Area/Stream with yearly/monthly targets + YTD/MTD
  - Billing  : one row per Stream with Jan..Dec billed days

Formulas are read via data_only=True, i.e. we trust Excel's own cached
calculated values (refreshed automatically whenever the user saves the file
in Excel). This keeps this reader fast and avoids re-implementing formula
engines, while still "using existing formulas" as instructed.
"""
from __future__ import annotations

import ast
import logging
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import range_boundaries
from openpyxl.utils.cell import coordinate_from_string, get_column_letter

from services.sharepoint import is_sharepoint_configured

logger = logging.getLogger("excel_reader")

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

_FORMULA_REF_RE = re.compile(r"(?:(?P<sheet>'[^']+'|[A-Za-z0-9_]+)!)?(?P<ref>\$?[A-Za-z]{1,3}\$?[0-9]{1,7})")


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return round(v, 2)
    if isinstance(v, str):
        s = v.strip()
        return s if s != "" else None
    return v


def _is_formula(v: Any) -> bool:
    return isinstance(v, str) and v.startswith("=")


def _safe_eval(expr: str) -> float:
    node = ast.parse(expr, mode="eval")

    def _check(n):
        if isinstance(n, ast.Expression):
            return _check(n.body)
        if isinstance(n, ast.BinOp):
            return _check(n.left) and _check(n.right) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod))
        if isinstance(n, ast.UnaryOp):
            return isinstance(n.op, (ast.UAdd, ast.USub)) and _check(n.operand)
        if isinstance(n, ast.Constant):
            return isinstance(n.value, (int, float))
        return False

    if not _check(node):
        raise ValueError(f"Unsafe expression: {expr}")
    return eval(compile(node, "<formula>", "eval"), {"__builtins__": {}}, {})


def _normalize_coord(ref: str) -> str:
    return ref.replace("$", "")


def _split_sheet_ref(value: str) -> tuple[str | None, str]:
    if "!" in value:
        sheet_name, coord = value.split("!", 1)
        return sheet_name.strip("'"), coord
    return None, value


def _resolve_ref(sheet_name: str | None, ref: str, current_ws, wb_raw, wb_values, memo):
    sheet = sheet_name.strip("'") if sheet_name else current_ws.title
    if sheet not in wb_raw.sheetnames:
        return None
    raw_ws = wb_raw[sheet]
    value_ws = wb_values[sheet] if sheet in wb_values.sheetnames else None
    coord = _normalize_coord(ref)
    memo_key = (sheet, coord)
    if memo_key in memo:
        return memo[memo_key]

    value = None
    if value_ws is not None:
        value_cell = value_ws[coord]
        if not _is_formula(value_cell.value) and value_cell.value is not None:
            value = _clean(value_cell.value)

    if value is None:
        raw_value = raw_ws[coord].value
        if _is_formula(raw_value):
            value = _eval_formula_string(raw_value, raw_ws, wb_raw, wb_values, memo)
        else:
            value = _clean(raw_value)

    memo[memo_key] = value
    return value


def _eval_range_arg(arg: str, current_ws, wb_raw, wb_values, memo) -> float:
    sheet_name, refs = _split_sheet_ref(arg)
    if ":" not in refs:
        return _resolve_ref(sheet_name, refs, current_ws, wb_raw, wb_values, memo) or 0

    left_ref, right_ref = refs.split(":", 1)
    min_col, min_row, max_col, max_row = range_boundaries(f"{left_ref}:{right_ref}")
    total = 0.0
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            coord = f"{get_column_letter(col)}{row}"
            total += _resolve_ref(sheet_name, coord, current_ws, wb_raw, wb_values, memo) or 0
    return total


def _eval_sum_args(arg_text: str, current_ws, wb_raw, wb_values, memo) -> float:
    total = 0.0
    for part in re.split(r"\s*,\s*", arg_text.strip()):
        if not part:
            continue
        if ":" in part:
            total += _eval_range_arg(part, current_ws, wb_raw, wb_values, memo)
            continue
        if _FORMULA_REF_RE.fullmatch(part):
            total += _resolve_ref(*_FORMULA_REF_RE.fullmatch(part).groups(), current_ws, wb_raw, wb_values, memo) or 0
            continue
        try:
            total += float(part)
        except ValueError:
            total += 0
    return total


def _eval_formula_string(raw_formula: str, current_ws, wb_raw, wb_values, memo):
    formula = raw_formula.strip()
    if formula.startswith("="):
        formula = formula[1:]
    if formula.upper().startswith("SUM(") and formula.endswith(")"):
        return _eval_sum_args(formula[4:-1], current_ws, wb_raw, wb_values, memo)

    def replace_ref(match):
        sheet_name = match.group("sheet")
        if sheet_name:
            sheet_name = sheet_name.strip("'")
        ref = match.group("ref")
        value = _resolve_ref(sheet_name, ref, current_ws, wb_raw, wb_values, memo) or 0
        return str(value)

    replaced = _FORMULA_REF_RE.sub(replace_ref, formula)
    replaced = replaced.replace("^", "**")
    return _safe_eval(replaced)


def _sheet_to_rows(ws, raw_ws, wb_raw, wb_values) -> list[dict]:
    """Generic sheet -> list of dict rows, keyed by the header row (row 1)."""
    headers = []
    for cell in ws[1]:
        headers.append(str(cell.value).strip() if cell.value else f"col_{cell.column}")

    rows = []
    raw_rows = raw_ws.iter_rows(min_row=2, values_only=False) if raw_ws is not None else None
    memo: dict[tuple[str, str], Any] = {}

    for row in ws.iter_rows(min_row=2, values_only=False):
        raw_row = next(raw_rows) if raw_rows is not None else None
        values = []
        for idx, c in enumerate(row):
            v = c.value
            if v is None and raw_row is not None:
                raw_c = raw_row[idx]
                if _is_formula(raw_c.value):
                    try:
                        v = _eval_formula_string(raw_c.value, raw_ws, wb_raw, wb_values, memo)
                    except Exception:
                        v = None
            values.append(v)
        if all(v is None for v in values):
            continue
        record = {}
        for h, v in zip(headers, values):
            record[h] = _clean(v)
        rows.append(record)
    return rows


def _find_sheet(wb, *keywords: str):
    """Find a worksheet whose name contains any of the given keywords (case-insensitive)."""
    for name in wb.sheetnames:
        low = name.lower()
        if any(k in low for k in keywords):
            return wb[name]
    return None


# ---------------------------------------------------------------------------
# Mandays (raw tasks)
# ---------------------------------------------------------------------------
def _parse_mandays(ws, raw_ws, wb_raw, wb_values) -> list[dict]:
    rows = _sheet_to_rows(ws, raw_ws, wb_raw, wb_values)
    tasks = []
    for r in rows:
        project = r.get("Project")
        stream = r.get("Stream")
        if not project and not stream:
            continue  # fully blank / spacer row
        tasks.append({
            "id": r.get("S.No"),
            "project": project,
            "priority": r.get("NBP Priority"),
            "stream": stream,
            "sprint": r.get("Sprint"),
            "scope_shared": r.get("Scope Shared?"),
            "timeline": r.get("Tentative Timeline"),
            "status": r.get("Efforts Approved"),  # Approved / Not Approved
            "days_approved": r.get("Days Approved") or 0,
            "approval_type": r.get("Approval Type"),
            "jira": r.get("JIRA ticket"),
            "invoiced_30": r.get("30% Invoiced"),
            "invoiced_45": r.get("45% Invoiced"),
            "invoiced_25": r.get("25% Invoiced"),
            "remaining": r.get("Remaining") or 0,
        })
    return tasks


# ---------------------------------------------------------------------------
# Targets (per-stream summary)
# ---------------------------------------------------------------------------
def _parse_targets(ws, raw_ws, wb_raw, wb_values) -> tuple[list[dict], dict]:
    """
    Only the primary Area/Responsible/.../YTD Remaining table (rows directly
    under the header row) is parsed. Some workbooks keep a secondary manual
    pivot-style block ("Stream" / "Sum of Days Approved") further down the same
    sheet for reference; we stop as soon as we hit the first blank Area cell
    after the header so that block is not mistaken for stream data.
    """
    rows = _sheet_to_rows(ws, raw_ws, wb_raw, wb_values)
    streams = []
    total = {}
    for r in rows:
        area = r.get("Area")
        if not area:
            break  # end of the primary table - ignore any secondary blocks below
        record = {
            "area": area,
            "responsible": r.get("Responsible"),
            "yearly_target": r.get("Yearly Target") or 0,
            "monthly_target": r.get("Monthly Target") or 0,
            "mtd_billed": r.get("MTD Billed") or 0,
            "mtd_approved": r.get("MTD Approved") or 0,
            "mtd_remaining": r.get("MTD Remaining") or 0,
            "ytd_approved": r.get("YTD Approved") or 0,
            "ytd_billed": r.get("YTD Billed") or 0,
            "ytd_remaining": r.get("YTD Remaining") or 0,
        }
        if area.strip().lower().startswith("total"):
            total = record
            break  # primary table ends at the Total row; ignore any block below it
        else:
            streams.append(record)
    return streams, total


# ---------------------------------------------------------------------------
# Billing (monthly billed days per stream)
# ---------------------------------------------------------------------------
def _parse_billing(ws, raw_ws, wb_raw, wb_values) -> list[dict]:
    """
    The Billing sheet has a primary block in columns A..N (Stream, Jan..Dec, Total)
    and a mirrored block starting at column W used internally for chart ranges in
    the original workbook. We only read the primary block (A..N) since it is the
    source of truth; new columns/rows are still picked up because we read headers
    dynamically and stop at the first fully-empty header.
    """
    headers = []
    for cell in ws[1]:
        val = str(cell.value).strip() if cell.value else ""
        if cell.column > 1 and val == "" and cell.column < 15:
            headers.append(f"col_{cell.column}")
        else:
            headers.append(val)
        if cell.column >= 14:  # stop after column N (Total) - primary block only
            break

    billing = []
    memo: dict[tuple[str, str], Any] = {}
    for row_idx in range(2, ws.max_row + 1):
        stream_cell = ws.cell(row=row_idx, column=1)
        raw_row = raw_ws[row_idx] if raw_ws is not None else None
        stream_value = stream_cell.value
        if stream_value is None and raw_row is not None:
            stream_value = raw_row[0].value
        stream = _clean(stream_value)
        if not stream:
            continue

        months = {}
        for i, m in enumerate(MONTHS, start=2):
            cell = ws.cell(row=row_idx, column=i)
            val = cell.value
            if val is None and raw_row is not None:
                raw_cell = raw_row[i - 1]
                if _is_formula(raw_cell.value):
                    try:
                        val = _eval_formula_string(raw_cell.value, raw_ws, wb_raw, wb_values, memo)
                    except Exception:
                        val = None
                else:
                    val = raw_cell.value
            months[m] = _clean(val) or 0

        total_cell = ws.cell(row=row_idx, column=14)
        total = total_cell.value
        if total is None and raw_row is not None:
            raw_total = raw_row[13].value
            if _is_formula(raw_total):
                try:
                    total = _eval_formula_string(raw_total, raw_ws, wb_raw, wb_values, memo)
                except Exception:
                    total = None
            else:
                total = raw_total
        total = _clean(total) if total is not None else None

        billing.append({
            "stream": stream,
            "months": months,
            "total": total if total is not None else round(sum(months.values()), 2),
        })
    return billing


# ---------------------------------------------------------------------------
# Aggregations / derived analytics
# ---------------------------------------------------------------------------
def _build_insights(streams: list[dict], total: dict, tasks: list[dict]) -> list[dict]:
    insights = []
    if not streams:
        return insights

    by_ytd_approved = sorted(streams, key=lambda s: s["ytd_approved"], reverse=True)
    best = by_ytd_approved[0]
    worst = by_ytd_approved[-1]

    insights.append({"type": "positive", "text": f"{best['area']} leads YTD approved effort at {best['ytd_approved']} days."})
    insights.append({"type": "warning", "text": f"{worst['area']} has the lowest YTD approved effort at {worst['ytd_approved']} days."})

    by_ytd_billed = sorted(streams, key=lambda s: s["ytd_billed"], reverse=True)
    insights.append({"type": "positive", "text": f"{by_ytd_billed[0]['area']} has billed the most YTD at {by_ytd_billed[0]['ytd_billed']} days."})

    yearly_total = total.get("yearly_target") or sum(s["yearly_target"] for s in streams)
    ytd_approved_total = total.get("ytd_approved") or sum(s["ytd_approved"] for s in streams)
    pct = round((ytd_approved_total / yearly_total) * 100, 1) if yearly_total else 0
    insights.append({"type": "info", "text": f"Overall progress toward the yearly target is {pct}% ({ytd_approved_total} of {yearly_total} days approved)."})

    remaining_total = total.get("ytd_remaining") or (yearly_total - ytd_approved_total)
    insights.append({"type": "info", "text": f"{remaining_total} days remain to reach the yearly target across all streams."})

    behind = [s for s in streams if s["yearly_target"] and (s["ytd_approved"] / s["yearly_target"]) < 0.5]
    for s in behind:
        insights.append({"type": "warning", "text": f"{s['area']} is behind schedule at {round((s['ytd_approved']/s['yearly_target'])*100,1)}% of its yearly target."})

    exceeding = [s for s in streams if s["monthly_target"] and s["mtd_approved"] >= s["monthly_target"]]
    for s in exceeding:
        insights.append({"type": "positive", "text": f"{s['area']} has met or exceeded its monthly target."})

    approved_count = sum(1 for t in tasks if (t.get("status") or "").lower() == "approved")
    not_approved_count = sum(1 for t in tasks if (t.get("status") or "").lower() == "not approved")
    if approved_count or not_approved_count:
        insights.append({"type": "info", "text": f"{approved_count} tasks are approved and {not_approved_count} are not yet approved out of {len(tasks)} total logged efforts."})

    return insights


def _build_notifications(streams: list[dict], total: dict) -> list[dict]:
    notes = []
    for s in streams:
        if s["monthly_target"] and s["mtd_approved"] >= s["monthly_target"]:
            notes.append({"level": "success", "text": f"Monthly target achieved for {s['area']}."})
        if s["yearly_target"] and s["ytd_approved"] >= s["yearly_target"]:
            notes.append({"level": "success", "text": f"Yearly target achieved for {s['area']}."})
        if s["yearly_target"] and s["ytd_remaining"] > 0.7 * s["yearly_target"]:
            notes.append({"level": "danger", "text": f"{s['area']} still has over 70% of its yearly target remaining."})
    notes.append({"level": "info", "text": "Data refreshed successfully."})
    return notes


def load_workbook_data(path: str | Path) -> dict:
    """
    Main entry point: read the workbook and return the full JSON payload.

    NOTE: this function only ever reads the local file at `path`. It does NOT
    reach out to SharePoint - that's handled separately by a dedicated sync
    loop (see services.sharepoint.ensure_local_workbook, invoked periodically
    by services.watcher.start_sharepoint_sync). Keeping those two concerns
    separate avoids a self-triggering loop where downloading a fresh copy
    changes the file's mtime, which the local watcher/poller picks up and
    reloads, which - if it also re-downloaded - would race against the
    previous download's still-open file handles and fail with
    "PermissionError: [WinError 5] Access is denied" on Windows.
    """
    path = Path(path)
    wb_values = openpyxl.load_workbook(path, data_only=True)
    wb_raw = openpyxl.load_workbook(path, data_only=False)
    try:
        mandays_ws = _find_sheet(wb_values, "manday", "task", "raw")
        targets_ws = _find_sheet(wb_values, "target", "summary")
        billing_ws = _find_sheet(wb_values, "billing", "bill")

        mandays_ws_raw = wb_raw[mandays_ws.title] if mandays_ws is not None and mandays_ws.title in wb_raw.sheetnames else None
        targets_ws_raw = wb_raw[targets_ws.title] if targets_ws is not None and targets_ws.title in wb_raw.sheetnames else None
        billing_ws_raw = wb_raw[billing_ws.title] if billing_ws is not None and billing_ws.title in wb_raw.sheetnames else None

        tasks = _parse_mandays(mandays_ws, mandays_ws_raw, wb_raw, wb_values) if mandays_ws is not None else []
        streams, total = _parse_targets(targets_ws, targets_ws_raw, wb_raw, wb_values) if targets_ws is not None else ([], {})
        billing = _parse_billing(billing_ws, billing_ws_raw, wb_raw, wb_values) if billing_ws is not None else []

        # Contribution % of YTD approved per stream (for pie chart)
        ytd_sum = sum(s["ytd_approved"] for s in streams) or 1
        for s in streams:
            s["contribution_pct"] = round((s["ytd_approved"] / ytd_sum) * 100, 1)

        # Responsible-person performance (rollup of streams they own)
        responsible_perf: dict[str, float] = {}
        for s in streams:
            who = s.get("responsible") or "Unassigned"
            responsible_perf[who] = responsible_perf.get(who, 0) + (s["ytd_approved"] or 0)
        responsible_perf_list = [{"responsible": k, "ytd_approved": round(v, 2)} for k, v in
                                  sorted(responsible_perf.items(), key=lambda kv: kv[1], reverse=True)]

        # Distinct filter dimensions
        areas = sorted({str(t["stream"]) for t in tasks if t.get("stream")})
        responsibles = sorted({str(s["responsible"]) for s in streams if s.get("responsible")})
        sprints = sorted({str(t["sprint"]) for t in tasks if t.get("sprint")})

        payload = {
            "meta": {
                "generated_at": datetime.now().isoformat(),
                "source_file": path.name,
                "source_path": str(path),
                "source_type": "sharepoint" if is_sharepoint_configured() else "local",
                "sheet_names": wb_values.sheetnames,
                "task_count": len(tasks),
                "stream_count": len(streams),
            },
            "total": total,
            "streams": streams,
            "billing": billing,
            "tasks": tasks,
            "responsible_performance": responsible_perf_list,
            "insights": _build_insights(streams, total, tasks),
            "notifications": _build_notifications(streams, total),
            "filters": {
                "areas": areas,
                "responsibles": responsibles,
                "sprints": sprints,
                "months": MONTHS,
            },
        }
        return payload
    finally:
        # Always release the file handles, even on error, so the file is never
        # left locked for a subsequent SharePoint download/replace on Windows.
        wb_values.close()
        wb_raw.close()