"""ATS-safe HTML and PDF renderer using Jinja2 + Headless Google Chrome (or Playwright fallback)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from work_applicator.config import Settings
from work_applicator.schemas import GuardrailReport, TailoredApplicationPackage


@dataclass(frozen=True)
class RenderedArtifacts:
    """Paths to generated HTML, PDF, and audit JSON artifacts for one application."""

    run_dir: Path
    cv_html: Path
    cv_pdf: Optional[Path]
    cl_html: Path
    cl_pdf: Optional[Path]
    package_json: Path
    guardrail_json: Path


def _slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text.strip()).strip("_")
    return (cleaned[:max_len] or "Application")


def _find_chrome_binary(configured_path: str) -> Optional[str]:
    candidates = [
        configured_path,
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def html_to_pdf(html_path: Path, pdf_path: Path, chrome_binary_path: str = "") -> Optional[Path]:
    """Convert an HTML file into a crisp ATS-parseable PDF via Chrome headless or Playwright."""
    chrome = _find_chrome_binary(chrome_binary_path)
    if chrome:
        with tempfile.TemporaryDirectory(prefix="work_app_chrome_") as tmp_profile:
            cmd = [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-pdf-header-footer",
                f"--user-data-dir={tmp_profile}",
                f"--print-to-pdf={pdf_path.resolve()}",
                html_path.resolve().as_uri(),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode == 0 and pdf_path.exists() and pdf_path.stat().st_size > 0:
                return pdf_path

    # Fallback: Playwright Chromium if available
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(html_path.resolve().as_uri(), wait_until="networkidle")
            page.pdf(path=str(pdf_path.resolve()), format="A4", print_background=True)
            browser.close()
        if pdf_path.exists() and pdf_path.stat().st_size > 0:
            return pdf_path
    except Exception:
        return None
    return None


def render_application_package(
    pkg: TailoredApplicationPackage,
    report: GuardrailReport,
    master_profile: Dict[str, Any],
    settings: Settings,
    render_pdf: bool = True,
) -> RenderedArtifacts:
    """Render tailored CV and Cover Letter to HTML + PDF inside a dated per-application directory."""
    env = Environment(
        loader=FileSystemLoader(str(settings.templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    today = date.today()
    company_slug = _slugify(pkg.job.company_name, max_len=28)
    role_slug = _slugify(pkg.job.job_title, max_len=28)
    run_dir = settings.output_dir / f"{today.isoformat()}_{company_slug}_{role_slug}"
    run_dir.mkdir(parents=True, exist_ok=True)

    cv_stem = f"Muhammad_Izraf_Zuhdi_CV_{company_slug}"
    cl_stem = f"Muhammad_Izraf_Zuhdi_Cover_Letter_{company_slug}"

    context = {
        "candidate": master_profile["candidate"],
        "education": master_profile["education"],
        "languages": master_profile["languages"],
        "job": pkg.job,
        "cv": pkg.cv,
        "cover_letter": pkg.cover_letter,
        "formatted_date": today.strftime("%d %B %Y"),
    }

    cv_html_path = run_dir / f"{cv_stem}.html"
    cl_html_path = run_dir / f"{cl_stem}.html"
    cv_html_path.write_text(env.get_template("cv_ats.html").render(**context), encoding="utf-8")
    cl_html_path.write_text(env.get_template("cover_letter.html").render(**context), encoding="utf-8")

    cv_pdf_path: Optional[Path] = None
    cl_pdf_path: Optional[Path] = None
    if render_pdf:
        cv_pdf_path = html_to_pdf(cv_html_path, run_dir / f"{cv_stem}.pdf", settings.chrome_binary_path)
        cl_pdf_path = html_to_pdf(cl_html_path, run_dir / f"{cl_stem}.pdf", settings.chrome_binary_path)

    pkg_json = run_dir / "application_package.json"
    report_json = run_dir / "guardrail_report.json"
    pkg_json.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    report_json.write_text(report.model_dump_json(indent=2), encoding="utf-8")

    return RenderedArtifacts(
        run_dir=run_dir,
        cv_html=cv_html_path,
        cv_pdf=cv_pdf_path,
        cl_html=cl_html_path,
        cl_pdf=cl_pdf_path,
        package_json=pkg_json,
        guardrail_json=report_json,
    )
