"""Unit tests for deterministic zero-hallucination guardrails."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from work_applicator.config import Settings, load_json_file
from work_applicator.guardrails import format_repair_prompt, validate_package
from work_applicator.tailor_engine import tailor_application


def _sample_package():
    settings = Settings.load()
    profile = load_json_file(settings.master_profile_path)
    jd_path = settings.root_dir / "tests" / "fixtures" / "sample_jd_junior_ai_eng.txt"
    pkg, report = tailor_application(
        raw_jd_text=jd_path.read_text(encoding="utf-8"),
        master_profile=profile,
        settings=settings,
        dry_run=True,
    )
    return pkg, report, profile


def test_clean_dry_run_passes_all_guardrails():
    pkg, report, _profile = _sample_package()
    assert report.passed is True
    assert not [v for v in report.violations if v.severity == "ERROR"]
    # Even though the JD asks for SQL & Power BI as nice-to-have, they stay in honest_skill_gaps only
    assert "sql" in [g.lower() for g in pkg.fit.honest_skill_gaps]
    assert "power bi" in [g.lower() for g in pkg.fit.honest_skill_gaps]
    assert report.hiring_manager_note_chars <= 300


def test_blocks_sql_and_power_bi_hallucination():
    pkg, _report, profile = _sample_package()
    mutated = deepcopy(pkg)
    mutated.cv.skills[0] += ", SQL Query Optimization, Power BI"
    report = validate_package(mutated, profile)

    assert report.passed is False
    rules = {v.rule for v in report.violations}
    assert "FORBIDDEN_UNVERIFIED_SKILL" in rules
    repair = format_repair_prompt(report)
    assert "FORBIDDEN_UNVERIFIED_SKILL" in repair


def test_blocks_outdated_capbay_date_and_fabricated_metrics():
    pkg, _report, profile = _sample_package()
    mutated = deepcopy(pkg)
    mutated.cv.experience[0].dates = "Sep 2023 - Oct 2026"
    mutated.cv.experience[0].bullets[0] = (
        "Automated ingestion across 14 operational tables serving 520 corporate clients, improving accuracy by 45%."
    )
    report = validate_package(mutated, profile)

    assert report.passed is False
    rules = {v.rule for v in report.violations}
    assert "EMPLOYMENT_DATE_MISMATCH" in rules
    assert "FORBIDDEN_FABRICATED_CLAIM" in rules
    assert "UNVERIFIED_PERCENTAGE_METRIC" in rules


def test_blocks_overlong_linkedin_note_and_bad_title():
    pkg, _report, profile = _sample_package()
    mutated = deepcopy(pkg)
    mutated.job.job_title = "SME / Local Entity (Filtered Out)"
    mutated.outreach.hiring_manager_note = "A" * 320
    report = validate_package(mutated, profile)

    assert report.passed is False
    rules = {v.rule for v in report.violations}
    assert "INVALID_JOB_METADATA" in rules
    assert "LINKEDIN_NOTE_TOO_LONG" in rules
