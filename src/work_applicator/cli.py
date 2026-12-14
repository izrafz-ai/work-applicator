"""Command-line interface for Work Applicator v3.0."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from work_applicator.batch_runner import run_batch
from work_applicator.config import Settings, load_json_file
from work_applicator.form_copilot import launch_form_copilot
from work_applicator.jd_extractor import extract_jd
from work_applicator.pdf_renderer import render_application_package
from work_applicator.sheets_sync import (
    append_outreach_hub,
    sync_vault_from_sheet,
    upsert_application_tracker,
)
from work_applicator.tailor_engine import tailor_application


def _cmd_apply(args: argparse.Namespace, settings: Settings) -> int:
    master_profile = load_json_file(settings.master_profile_path)
    qa_profile = load_json_file(settings.qa_profile_path)

    jd_file = Path(args.jd_file) if args.jd_file else None
    raw_jd = extract_jd(
        url=args.url or "",
        jd_file=jd_file,
        jd_text=args.jd_text or "",
        use_browser=args.use_browser,
        profile_dir=settings.browser_profile_dir if args.use_browser else None,
    )

    pkg, report = tailor_application(
        raw_jd_text=raw_jd,
        master_profile=master_profile,
        settings=settings,
        source_url=args.url or "",
        company_override=args.company or "",
        title_override=args.title or "",
        location_override=args.location or "",
        dry_run=args.dry_run,
    )

    artifacts = render_application_package(
        pkg=pkg,
        report=report,
        master_profile=master_profile,
        settings=settings,
        render_pdf=not args.no_pdf,
    )

    print("\n" + "=" * 68)
    print(f"WORK APPLICATOR v3.0  |  Mode: {report.source_mode}")
    print("=" * 68)
    print(f"Company          : {pkg.job.company_name}")
    print(f"Role             : {pkg.job.job_title} ({pkg.job.location})")
    print(f"Portal           : {pkg.job.portal_type}")
    print(f"Selected Track   : {pkg.fit.selected_track}")
    print(f"Role Fit Score   : {pkg.fit.fit_score_pct}% ({pkg.fit.fit_verdict})")
    print(f"ATS Coverage     : {report.ats_keyword_coverage_pct}% (honest verified keywords)")
    print(f"Honest Gaps      : {', '.join(pkg.fit.honest_skill_gaps) or 'None'}")
    print(f"Guardrail Audit  : {'PASS ✅' if report.passed else 'FAILED ❌'} (attempts: {report.attempts_used})")
    if report.violations:
        for v in report.violations:
            print(f"  - [{v.severity}] {v.rule} ({v.field}): {v.detail}")
    print("-" * 68)
    print(f"Output Folder    : {artifacts.run_dir}")
    print(f"CV PDF           : {artifacts.cv_pdf or '(HTML only — Chrome/Playwright unavailable)'}")
    print(f"Cover Letter PDF : {artifacts.cl_pdf or '(HTML only — Chrome/Playwright unavailable)'}")
    print(f"LinkedIn Note    : ({report.hiring_manager_note_chars}/300 chars) {pkg.outreach.hiring_manager_note}")
    print("=" * 68)

    if args.sync_sheets:
        action, row_num = upsert_application_tracker(
            pkg=pkg,
            report=report,
            artifacts=artifacts,
            settings=settings,
            status=args.status,
        )
        append_outreach_hub(pkg=pkg, settings=settings)
        print(f"Google Sheets    : APPLICATION_TRACKER row {row_num} ({action}) & MNC_OUTREACH_HUB synced ✅")

    if args.copilot:
        if not args.url:
            print("Skipping --copilot because no --url was provided.", file=sys.stderr)
        else:
            launch_form_copilot(
                url=args.url,
                artifacts=artifacts,
                qa_profile=qa_profile,
                settings=settings,
            )

    return 0 if report.passed else 2


def _cmd_eval(args: argparse.Namespace, settings: Settings) -> int:
    master_profile = load_json_file(settings.master_profile_path)
    fixtures_dir = Path(args.fixtures_dir) if args.fixtures_dir else (settings.root_dir / "tests" / "fixtures")
    jd_files = sorted(fixtures_dir.glob("*.txt"))
    if not jd_files:
        print(f"No fixture *.txt JDs found in {fixtures_dir}", file=sys.stderr)
        return 1

    print("\nWORK APPLICATOR v3.0 — GUARDRAIL EVALUATION HARNESS")
    print("-" * 82)
    print(f"{'Fixture':<30} {'Track':<12} {'Fit':<8} {'ATS':<6} {'Note':<9} {'Guardrail'}")
    print("-" * 82)

    all_passed = True
    for jd_path in jd_files:
        raw_jd = jd_path.read_text(encoding="utf-8")
        pkg, report = tailor_application(
            raw_jd_text=raw_jd,
            master_profile=master_profile,
            settings=settings,
            dry_run=args.dry_run,
        )
        track_short = "Track 1" if pkg.fit.selected_track.startswith("1.") else "Track 2"
        status = "PASS ✅" if report.passed else f"FAIL ({len(report.violations)}) ❌"
        if not report.passed:
            all_passed = False
        print(
            f"{jd_path.name:<30} {track_short:<12} "
            f"{pkg.fit.fit_score_pct:>3}%    {report.ats_keyword_coverage_pct:>3}%   "
            f"{report.hiring_manager_note_chars:>3}/300   {status}"
        )
    print("-" * 82)
    return 0 if all_passed else 2


def _cmd_batch(args: argparse.Namespace, settings: Settings) -> int:
    input_path = Path(args.input)
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    items = payload.get("extracted_jds", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        print(f"No job entries found in {input_path}", file=sys.stderr)
        return 1

    outcomes = run_batch(
        batch_items=items,
        settings=settings,
        min_fit=args.min_fit,
        dry_run=args.dry_run,
        render_pdf=not args.no_pdf,
        sync_sheets=args.sync_sheets,
    )

    print("\nWORK APPLICATOR v3.0 — BATCH MODE SUMMARY")
    print("=" * 98)
    print(f"{'Company':<26} {'Role':<26} {'Fit':<8} {'Status':<18} {'CV PDF'}")
    print("-" * 98)
    ready_count = 0
    for o in outcomes:
        if o.status == "READY_TO_APPLY":
            ready_count += 1
        pdf_name = Path(o.cv_pdf).name if o.cv_pdf else "-"
        print(
            f"{o.company[:25]:<26} {o.title[:25]:<26} "
            f"{o.fit_score_pct:>3}%    {o.status:<18} {pdf_name}"
        )
    print("=" * 98)
    print(f"Qualified & PDFs generated: {ready_count}/{len(outcomes)}  (min_fit={args.min_fit}%)")
    if args.sync_sheets:
        print("Google Sheets synced: JOB_QUEUE, APPLICATION_TRACKER & MNC_OUTREACH_HUB ✅")
    return 0


def _cmd_sync_vault(_args: argparse.Namespace, settings: Settings) -> int:
    profile = sync_vault_from_sheet(settings)
    print(f"Synced {len(profile.get('tracks', {}))} tracks from MASTER_VAULT -> {settings.master_profile_path}")
    for track_id in profile.get("tracks", {}):
        print(f"  - {track_id}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="work-applicator",
        description="Work Applicator v3.0 — Guardrailed LLM job application & CV tailoring agent.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_apply = sub.add_parser("apply", help="Tailor CV/Cover Letter/Outreach for a target JD and render PDFs.")
    p_apply.add_argument("--url", default="", help="Job posting URL (JobStreet, LinkedIn, Greenhouse, etc.).")
    p_apply.add_argument("--jd-file", default="", help="Path to a local .txt file containing the JD.")
    p_apply.add_argument("--jd-text", default="", help="Inline job description text.")
    p_apply.add_argument("--company", default="", help="Optional company name override.")
    p_apply.add_argument("--title", default="", help="Optional job title override.")
    p_apply.add_argument("--location", default="", help="Optional location override.")
    p_apply.add_argument("--dry-run", action="store_true", help="Run deterministic offline tailoring without Gemini API.")
    p_apply.add_argument("--no-pdf", action="store_true", help="Skip PDF conversion and output HTML/JSON only.")
    p_apply.add_argument("--sync-sheets", action="store_true", help="Upsert tracker row & outreach into Google Sheets.")
    p_apply.add_argument("--status", default="Ready to Apply", help="Application status when syncing to Sheets.")
    p_apply.add_argument("--use-browser", action="store_true", help="Use Playwright Chrome to render JS-heavy JD URLs.")
    p_apply.add_argument("--copilot", action="store_true", help="Open Playwright Form Copilot in Chrome after rendering.")

    p_batch = sub.add_parser("batch", help="Batch-filter, tailor, render PDFs, and sync multiple jobs at once.")
    p_batch.add_argument("--input", required=True, help="Path to JSON file containing extracted job entries.")
    p_batch.add_argument("--min-fit", type=int, default=55, help="Minimum honest fit score (0-100) to generate PDFs.")
    p_batch.add_argument("--dry-run", action="store_true", help="Run deterministic offline tailoring without Gemini API.")
    p_batch.add_argument("--no-pdf", action="store_true", help="Skip PDF rendering.")
    p_batch.add_argument("--sync-sheets", action="store_true", help="Sync results to JOB_QUEUE, APPLICATION_TRACKER & MNC_OUTREACH_HUB.")

    p_eval = sub.add_parser("eval", help="Run zero-hallucination guardrail evaluations across sample JDs.")
    p_eval.add_argument("--fixtures-dir", default="", help="Directory containing sample JD .txt files.")
    p_eval.add_argument("--dry-run", action="store_true", help="Evaluate using deterministic offline mode.")

    sub.add_parser("sync-vault", help="Refresh local master_profile.json tracks from Google Sheet MASTER_VAULT.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings.load()

    if args.command == "apply":
        return _cmd_apply(args, settings)
    if args.command == "batch":
        return _cmd_batch(args, settings)
    if args.command == "eval":
        return _cmd_eval(args, settings)
    if args.command == "sync-vault":
        return _cmd_sync_vault(args, settings)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
