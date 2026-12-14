"""End-to-end offline pipeline tests including ATS HTML and PDF rendering."""

from __future__ import annotations

from pathlib import Path

from work_applicator.config import Settings, load_json_file
from work_applicator.pdf_renderer import render_application_package
from work_applicator.tailor_engine import tailor_application


def test_end_to_end_pipeline_renders_html_and_pdf(tmp_path: Path):
    base_settings = Settings.load()
    test_settings = Settings(
        root_dir=base_settings.root_dir,
        data_dir=base_settings.data_dir,
        templates_dir=base_settings.templates_dir,
        output_dir=tmp_path,
        master_profile_path=base_settings.master_profile_path,
        qa_profile_path=base_settings.qa_profile_path,
        gemini_api_key="",
        gemini_model=base_settings.gemini_model,
        google_sheets_id=base_settings.google_sheets_id,
        google_service_account_json="",
        chrome_binary_path=base_settings.chrome_binary_path,
        browser_profile_dir=tmp_path / ".chrome_profile",
    )
    profile = load_json_file(test_settings.master_profile_path)
    jd_text = (base_settings.root_dir / "tests" / "fixtures" / "sample_jd_ai_automation.txt").read_text(
        encoding="utf-8"
    )

    pkg, report = tailor_application(
        raw_jd_text=jd_text,
        master_profile=profile,
        settings=test_settings,
        source_url="https://my.jobstreet.com/job/12345",
        dry_run=True,
    )
    assert report.passed is True
    assert pkg.job.portal_type == "JobStreet"
    assert pkg.fit.selected_track == "1. AI Automation & Workflow Engineer"

    artifacts = render_application_package(
        pkg=pkg,
        report=report,
        master_profile=profile,
        settings=test_settings,
        render_pdf=True,
    )
    assert artifacts.cv_html.exists()
    assert artifacts.cl_html.exists()
    assert artifacts.package_json.exists()
    assert artifacts.guardrail_json.exists()

    # Verify Chrome rendered valid PDFs if Google Chrome is installed locally
    if Path(test_settings.chrome_binary_path).exists():
        assert artifacts.cv_pdf is not None and artifacts.cv_pdf.exists()
        assert artifacts.cl_pdf is not None and artifacts.cl_pdf.exists()
        assert artifacts.cv_pdf.read_bytes()[:4] == b"%PDF"
        assert artifacts.cl_pdf.read_bytes()[:4] == b"%PDF"
