"""Batch processing engine for multi-job tailoring, fit filtering, PDF rendering, and Sheets sync.

Accepts a JSON list of job entries (e.g., extracted from Hiredly, JobStreet, or LinkedIn search pages),
automatically filters out poor-fit / senior / out-of-state trap listings, generates tailored 1-page ATS
PDFs for every qualifying role in a single run, and optionally syncs all results to Google Sheets.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from work_applicator.config import Settings, load_json_file
from work_applicator.jd_extractor import extract_jd
from work_applicator.pdf_renderer import render_application_package
from work_applicator.sheets_sync import (
    append_outreach_hub,
    upsert_application_tracker,
    upsert_job_queue,
)
from work_applicator.tailor_engine import tailor_application


@dataclass
class BatchJobOutcome:
    company: str
    title: str
    salary: str
    location: str
    url: str
    portal: str
    fit_score_pct: int
    fit_verdict: str
    selected_track: str
    status: str  # "READY_TO_APPLY" | "SKIPPED_LOW_FIT" | "ERROR"
    guardrail_passed: bool
    honest_gaps: List[str]
    reasoning: str
    cv_pdf: str = ""
    cl_pdf: str = ""
    run_dir: str = ""
    linkedin_note: str = ""


def run_batch(
    batch_items: List[Dict[str, Any]],
    settings: Settings,
    min_fit: int = 55,
    dry_run: bool = False,
    render_pdf: bool = True,
    sync_sheets: bool = False,
) -> List[BatchJobOutcome]:
    """Process a batch of job postings: filter, tailor, validate, render PDFs, and sync Sheets."""
    master_profile = load_json_file(settings.master_profile_path)
    outcomes: List[BatchJobOutcome] = []

    for item in batch_items:
        company = str(item.get("company", "")).strip()
        title = str(item.get("title", "")).strip()
        salary = str(item.get("salary", "Undisclosed")).strip()
        location = str(item.get("location", "Kuala Lumpur")).strip()
        url = str(item.get("url", "")).strip()
        raw_jd = str(item.get("full_jd_text", "")).strip()

        try:
            if not raw_jd and url:
                raw_jd = extract_jd(url=url)
            if not raw_jd:
                raise ValueError("Job entry is missing both `full_jd_text` and reachable `url`.")

            pkg, report = tailor_application(
                raw_jd_text=raw_jd,
                master_profile=master_profile,
                settings=settings,
                source_url=url,
                company_override=company,
                title_override=title,
                location_override=location,
                dry_run=dry_run,
            )

            qualified = (
                report.passed
                and pkg.fit.fit_score_pct >= min_fit
                and pkg.fit.fit_verdict != "SKIP"
            )

            if not qualified:
                outcome = BatchJobOutcome(
                    company=pkg.job.company_name,
                    title=pkg.job.job_title,
                    salary=salary,
                    location=pkg.job.location,
                    url=url,
                    portal=pkg.job.portal_type,
                    fit_score_pct=pkg.fit.fit_score_pct,
                    fit_verdict=pkg.fit.fit_verdict,
                    selected_track=pkg.fit.selected_track,
                    status="SKIPPED_LOW_FIT" if report.passed else "FAILED_GUARDRAIL",
                    guardrail_passed=report.passed,
                    honest_gaps=pkg.fit.honest_skill_gaps,
                    reasoning=pkg.fit.reasoning,
                )
                outcomes.append(outcome)
                if sync_sheets:
                    upsert_job_queue(
                        company=outcome.company,
                        title=outcome.title,
                        salary=outcome.salary,
                        location=outcome.location,
                        portal=outcome.portal,
                        url=outcome.url,
                        fit_label=f"{outcome.fit_score_pct}% ({outcome.fit_verdict})",
                        track=outcome.selected_track,
                        cv_pdf="",
                        status="Skipped (Auto-Filter)",
                        notes=outcome.reasoning[:180],
                        settings=settings,
                    )
                continue

            artifacts = render_application_package(
                pkg=pkg,
                report=report,
                master_profile=master_profile,
                settings=settings,
                render_pdf=render_pdf,
            )

            outcome = BatchJobOutcome(
                company=pkg.job.company_name,
                title=pkg.job.job_title,
                salary=salary,
                location=pkg.job.location,
                url=url,
                portal=pkg.job.portal_type,
                fit_score_pct=pkg.fit.fit_score_pct,
                fit_verdict=pkg.fit.fit_verdict,
                selected_track=pkg.fit.selected_track,
                status="READY_TO_APPLY",
                guardrail_passed=report.passed,
                honest_gaps=pkg.fit.honest_skill_gaps,
                reasoning=pkg.fit.reasoning,
                cv_pdf=str(artifacts.cv_pdf) if artifacts.cv_pdf else str(artifacts.cv_html),
                cl_pdf=str(artifacts.cl_pdf) if artifacts.cl_pdf else str(artifacts.cl_html),
                run_dir=str(artifacts.run_dir),
                linkedin_note=pkg.outreach.hiring_manager_note,
            )
            outcomes.append(outcome)

            if sync_sheets:
                upsert_application_tracker(
                    pkg=pkg,
                    report=report,
                    artifacts=artifacts,
                    settings=settings,
                    status="Ready to Apply (Batch)",
                )
                append_outreach_hub(pkg=pkg, settings=settings)
                upsert_job_queue(
                    company=outcome.company,
                    title=outcome.title,
                    salary=outcome.salary,
                    location=outcome.location,
                    portal=outcome.portal,
                    url=outcome.url,
                    fit_label=f"{outcome.fit_score_pct}% ({outcome.fit_verdict})",
                    track=outcome.selected_track,
                    cv_pdf=Path(outcome.cv_pdf).name,
                    status="Ready to Apply (PDF Generated)",
                    notes=f"Gaps: {', '.join(outcome.honest_gaps) or 'None'}",
                    settings=settings,
                )

        except Exception as exc:
            outcomes.append(
                BatchJobOutcome(
                    company=company or "Unknown",
                    title=title or "Unknown",
                    salary=salary,
                    location=location,
                    url=url,
                    portal="Direct",
                    fit_score_pct=0,
                    fit_verdict="SKIP",
                    selected_track="",
                    status="ERROR",
                    guardrail_passed=False,
                    honest_gaps=[],
                    reasoning=str(exc),
                )
            )

    settings.output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = settings.output_dir / f"batch_summary_{date.today().isoformat()}.json"
    summary_path.write_text(
        json.dumps([asdict(o) for o in outcomes], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return outcomes
