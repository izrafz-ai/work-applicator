"""Unit tests for Batch Mode filtering, tailoring, and PDF generation."""

from __future__ import annotations

import json
from pathlib import Path

from work_applicator.batch_runner import run_batch
from work_applicator.config import Settings


def test_batch_filters_mismatches_and_generates_qualified_pdfs(tmp_path: Path):
    base = Settings.load()
    test_settings = Settings(
        root_dir=base.root_dir,
        data_dir=base.data_dir,
        templates_dir=base.templates_dir,
        output_dir=tmp_path,
        master_profile_path=base.master_profile_path,
        qa_profile_path=base.qa_profile_path,
        gemini_api_key="",
        gemini_model=base.gemini_model,
        google_sheets_id=base.google_sheets_id,
        google_service_account_json="",
        chrome_binary_path=base.chrome_binary_path,
        browser_profile_dir=tmp_path / ".chrome_profile",
    )
    payload = json.loads((base.data_dir / "hiredly_batch_2026-12-14.json").read_text(encoding="utf-8"))
    outcomes = run_batch(
        batch_items=payload["extracted_jds"],
        settings=test_settings,
        min_fit=55,
        dry_run=True,
        render_pdf=True,
        sync_sheets=False,
    )

    by_company = {o.company: o for o in outcomes}
    assert by_company["Hiredly X"].status == "READY_TO_APPLY"
    assert by_company["ZUS COFFEE"].status == "READY_TO_APPLY"
    assert by_company["SuDu AI"].status == "READY_TO_APPLY"
    assert by_company["Celestica Gbs Malaysia Sdn. Bhd."].status == "SKIPPED_LOW_FIT"
    assert by_company["Mastercard"].status == "SKIPPED_LOW_FIT"

    for company in ("Hiredly X", "ZUS COFFEE", "SuDu AI"):
        assert by_company[company].guardrail_passed is True
        assert Path(by_company[company].cv_pdf).exists()
        assert Path(by_company[company].cl_pdf).exists()
