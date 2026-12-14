"""Google Sheets sync for JOB HUNTING ENGINE (upsert tracker rows + log outreach + pull vault).

Supports two backends seamlessly:
1. `gsheets` CLI (default when installed/authenticated in Antigravity — zero extra OAuth files needed).
2. `gspread` Service Account JSON (for standalone/CI runs when GOOGLE_SERVICE_ACCOUNT_JSON is set).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from work_applicator.config import Settings
from work_applicator.pdf_renderer import RenderedArtifacts
from work_applicator.schemas import GuardrailReport, TailoredApplicationPackage


def _run_gsheets_cli(args: List[str]) -> str:
    cmd = ["gsheets", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"gsheets CLI failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout


def _read_range(spreadsheet_id: str, a1_range: str, settings: Settings) -> List[List[Any]]:
    if settings.google_service_account_json and Path(settings.google_service_account_json).exists():
        import gspread

        gc = gspread.service_account(filename=settings.google_service_account_json)
        sh = gc.open_by_key(spreadsheet_id)
        tab_name, cell_range = a1_range.split("!", 1)
        ws = sh.worksheet(tab_name.strip("'"))
        return ws.get(cell_range)

    if shutil.which("gsheets"):
        out = _run_gsheets_cli(["readonly", "read", spreadsheet_id, a1_range, "--json"])
        return json.loads(out) if out.strip() else []

    raise RuntimeError(
        "No Google Sheets backend available. Either sign in to the `gsheets` CLI or set "
        "GOOGLE_SERVICE_ACCOUNT_JSON in .env."
    )


def _batch_ops(spreadsheet_id: str, ops: List[Dict[str, Any]], settings: Settings) -> None:
    if settings.google_service_account_json and Path(settings.google_service_account_json).exists():
        import gspread

        gc = gspread.service_account(filename=settings.google_service_account_json)
        sh = gc.open_by_key(spreadsheet_id)
        for op in ops:
            tab_name, cell_range = op["range"].split("!", 1)
            ws = sh.worksheet(tab_name.strip("'"))
            if op["op"] == "write":
                ws.update(cell_range, op["data"])
            elif op["op"] == "append":
                for row in op["data"]:
                    ws.append_row(row)
        return

    if shutil.which("gsheets"):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(ops, tmp, ensure_ascii=False)
            tmp_path = Path(tmp.name)
        try:
            _run_gsheets_cli(["mutate", "batch", spreadsheet_id, "-f", str(tmp_path)])
        finally:
            tmp_path.unlink(missing_ok=True)
        return

    raise RuntimeError("No Google Sheets write backend available.")


def upsert_application_tracker(
    pkg: TailoredApplicationPackage,
    report: GuardrailReport,
    artifacts: RenderedArtifacts,
    settings: Settings,
    status: str = "Ready to Apply",
) -> Tuple[str, int]:
    """Insert or update a row in APPLICATION_TRACKER keyed by (Company Name, Job Title).

    Eliminates duplicate tracker rows when re-tailoring the same job.
    Returns: ("updated" | "appended", row_number).
    """
    rows = _read_range(settings.google_sheets_id, "APPLICATION_TRACKER!A1:K250", settings)
    target_company = pkg.job.company_name.strip().lower()
    target_title = pkg.job.job_title.strip().lower()

    existing_row_num: Optional[int] = None
    for idx, row in enumerate(rows[1:], start=2):
        c = str(row[1]).strip().lower() if len(row) > 1 else ""
        t = str(row[2]).strip().lower() if len(row) > 2 else ""
        if c == target_company and t == target_title:
            existing_row_num = idx
            break

    guardrail_badge = "PASS" if report.passed else f"WARN ({len(report.violations)})"
    match_summary = (
        f"Fit {pkg.fit.fit_score_pct}% ({pkg.fit.fit_verdict}) | "
        f"ATS {report.ats_keyword_coverage_pct}% | Guardrail {guardrail_badge}"
    )
    row_values = [
        datetime.now().strftime("%m/%d/%Y"),
        pkg.job.company_name,
        pkg.job.job_title,
        pkg.fit.selected_track,
        pkg.job.portal_type,
        match_summary,
        str(artifacts.cv_html.name),
        str(artifacts.cv_pdf.name) if artifacts.cv_pdf else "HTML only",
        str(artifacts.cl_html.name),
        str(artifacts.cl_pdf.name) if artifacts.cl_pdf else "HTML only",
        status,
    ]

    if existing_row_num is not None:
        _batch_ops(
            settings.google_sheets_id,
            [{"op": "write", "range": f"APPLICATION_TRACKER!A{existing_row_num}:K{existing_row_num}", "data": [row_values]}],
            settings,
        )
        return "updated", existing_row_num

    next_row = max(len(rows) + 1, 2)
    _batch_ops(
        settings.google_sheets_id,
        [{"op": "append", "range": "APPLICATION_TRACKER!A1", "data": [row_values]}],
        settings,
    )
    return "appended", next_row


def append_outreach_hub(pkg: TailoredApplicationPackage, settings: Settings) -> None:
    """Append verified, natural LinkedIn outreach messages into MNC_OUTREACH_HUB."""
    score_label = f"{pkg.fit.fit_score_pct}/100 ({pkg.fit.fit_verdict})"
    row_values = [
        datetime.now().strftime("%Y-%m-%d %H:%M"),
        pkg.job.company_name,
        pkg.job.job_title,
        score_label,
        pkg.job.portal_type,
        pkg.outreach.hiring_manager_note,
        pkg.outreach.recruiter_inmail,
        pkg.outreach.headhunter_pitch,
    ]
    _batch_ops(
        settings.google_sheets_id,
        [{"op": "append", "range": "MNC_OUTREACH_HUB!A1", "data": [row_values]}],
        settings,
    )


JOB_QUEUE_HEADERS = [
    "Date Added",
    "Company",
    "Job Title",
    "Salary",
    "Location",
    "Portal",
    "Job URL",
    "Fit Score",
    "Track Selected",
    "Tailored CV PDF",
    "Queue Status",
    "Notes / Honest Gaps",
]


def ensure_job_queue_tab(settings: Settings) -> None:
    """Ensure the JOB_QUEUE tab exists with header row in JOB HUNTING ENGINE."""
    if shutil.which("gsheets"):
        sheets_raw = _run_gsheets_cli(["readonly", "list-sheets", settings.google_sheets_id, "--json"])
        sheets = json.loads(sheets_raw) if sheets_raw.strip() else []
        if not any(s.get("title") == "JOB_QUEUE" for s in sheets):
            _run_gsheets_cli(["mutate", "add-sheet", settings.google_sheets_id, "--title", "JOB_QUEUE"])
            _batch_ops(
                settings.google_sheets_id,
                [{"op": "write", "range": "JOB_QUEUE!A1:L1", "data": [JOB_QUEUE_HEADERS]}],
                settings,
            )
            return
        existing = _read_range(settings.google_sheets_id, "JOB_QUEUE!A1:L1", settings)
        if not existing:
            _batch_ops(
                settings.google_sheets_id,
                [{"op": "write", "range": "JOB_QUEUE!A1:L1", "data": [JOB_QUEUE_HEADERS]}],
                settings,
            )


def upsert_job_queue(
    company: str,
    title: str,
    salary: str,
    location: str,
    portal: str,
    url: str,
    fit_label: str,
    track: str,
    cv_pdf: str,
    status: str,
    notes: str,
    settings: Settings,
) -> Tuple[str, int]:
    """Upsert a batch-discovered job into JOB_QUEUE keyed by Job URL (or Company + Title)."""
    ensure_job_queue_tab(settings)
    rows = _read_range(settings.google_sheets_id, "JOB_QUEUE!A1:L300", settings)

    existing_row: Optional[int] = None
    url_norm = url.strip().lower()
    key_norm = (company.strip().lower(), title.strip().lower())
    for idx, row in enumerate(rows[1:], start=2):
        r_url = str(row[6]).strip().lower() if len(row) > 6 else ""
        r_key = (
            str(row[1]).strip().lower() if len(row) > 1 else "",
            str(row[2]).strip().lower() if len(row) > 2 else "",
        )
        if (url_norm and r_url == url_norm) or (r_key == key_norm):
            existing_row = idx
            break

    row_values = [
        datetime.now().strftime("%Y-%m-%d"),
        company,
        title,
        salary,
        location,
        portal,
        url,
        fit_label,
        track,
        cv_pdf,
        status,
        notes,
    ]
    if existing_row is not None:
        _batch_ops(
            settings.google_sheets_id,
            [{"op": "write", "range": f"JOB_QUEUE!A{existing_row}:L{existing_row}", "data": [row_values]}],
            settings,
        )
        return "updated", existing_row

    next_row = max(len(rows) + 1, 2)
    _batch_ops(
        settings.google_sheets_id,
        [{"op": "append", "range": "JOB_QUEUE!A1", "data": [row_values]}],
        settings,
    )
    return "appended", next_row


def sync_vault_from_sheet(settings: Settings) -> Dict[str, Any]:
    """Read live AI tracks from MASTER_VAULT and refresh local master_profile.json."""
    rows = _read_range(settings.google_sheets_id, "MASTER_VAULT!A1:Z10", settings)
    if len(rows) < 2:
        raise RuntimeError("MASTER_VAULT appears empty.")

    profile = json.loads(settings.master_profile_path.read_text(encoding="utf-8"))
    headers = rows[0]
    col = {name: i for i, name in enumerate(headers)}

    updated_tracks: Dict[str, Any] = {}
    for row in rows[1:]:
        if not row or not str(row[0]).strip():
            continue
        track_id = str(row[0]).strip()
        existing = profile.get("tracks", {}).get(track_id, {})

        def _val(key: str, default: str = "") -> str:
            idx = col.get(key)
            if idx is None or idx >= len(row):
                return default
            return str(row[idx]).strip()

        skills = [
            s
            for s in [
                _val("SKILLS_1 (AI & Workflow Automation)"),
                _val("SKILLS_2 (Languages & APIs)"),
                _val("SKILLS_3 (Applications & Tools)"),
                _val("SKILLS_4 (Domain & Operations)"),
            ]
            if s
        ]
        updated_tracks[track_id] = {
            "headline": _val("HEADLINE_V4", existing.get("headline", "")),
            "summary": _val("SUMMARY", existing.get("summary", "")),
            "skills": skills or existing.get("skills", []),
            "default_project_ids": existing.get(
                "default_project_ids",
                ["work_applicator", "job_hunting_engine", "vantage_app"],
            ),
        }

    if updated_tracks:
        profile["tracks"] = updated_tracks
        settings.master_profile_path.write_text(
            json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return profile
