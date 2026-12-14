"""Phase 2 Foundation: Human-in-the-loop Playwright Browser Form Copilot.

Opens the target job application in a visible, persistent Google Chrome profile so you stay
logged in to JobStreet, LinkedIn, and MNC portals. Auto-fills standard contact fields and
attaches your freshly generated CV & Cover Letter PDFs, then ALWAYS pauses before Submit
so you can verify answers, handle any custom questions/OTP/CAPTCHA, and click Submit yourself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from work_applicator.config import Settings
from work_applicator.pdf_renderer import RenderedArtifacts


FIELD_SELECTORS: List[tuple] = [
    ("first_name", ["input[name*='first_name' i]", "input[id*='first_name' i]", "input[autocomplete='given-name']"]),
    ("last_name", ["input[name*='last_name' i]", "input[id*='last_name' i]", "input[autocomplete='family-name']"]),
    ("full_name", ["input[name='name' i]", "input[id='name' i]", "input[autocomplete='name']"]),
    ("email", ["input[type='email']", "input[name*='email' i]", "input[id*='email' i]"]),
    ("phone", ["input[type='tel']", "input[name*='phone' i]", "input[id*='phone' i]"]),
    ("linkedin_url", ["input[name*='linkedin' i]", "input[id*='linkedin' i]", "input[placeholder*='linkedin' i]"]),
    ("github_url", ["input[name*='github' i]", "input[id*='github' i]", "input[placeholder*='github' i]"]),
]


def launch_form_copilot(
    url: str,
    artifacts: RenderedArtifacts,
    qa_profile: Dict[str, Any],
    settings: Settings,
) -> Dict[str, Any]:
    """Open application URL in headed Chrome, pre-fill common fields & PDF uploads, and pause for review."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run `pip install playwright` to use --copilot."
        ) from exc

    settings.browser_profile_dir.mkdir(parents=True, exist_ok=True)
    filled_fields: List[str] = []
    uploaded_files: List[str] = []

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(settings.browser_profile_dir),
            channel="chrome",
            headless=False,
            viewport={"width": 1280, "height": 900},
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)

        # Fill visible standard contact inputs without overwriting already-populated values
        for profile_key, selectors in FIELD_SELECTORS:
            value = str(qa_profile.get(profile_key, "")).strip()
            if not value:
                continue
            for sel in selectors:
                loc = page.locator(sel).first
                try:
                    if loc.count() > 0 and loc.is_visible() and not loc.input_value().strip():
                        loc.fill(value)
                        filled_fields.append(profile_key)
                        break
                except Exception:
                    continue

        # Upload tailored CV PDF (and Cover Letter PDF if a second file input exists)
        file_inputs = page.locator("input[type='file']")
        input_count = file_inputs.count()
        cv_path: Optional[Path] = artifacts.cv_pdf
        cl_path: Optional[Path] = artifacts.cl_pdf

        if input_count >= 1 and cv_path and cv_path.exists():
            try:
                file_inputs.nth(0).set_input_files(str(cv_path.resolve()))
                uploaded_files.append(cv_path.name)
            except Exception:
                pass
        if input_count >= 2 and cl_path and cl_path.exists():
            try:
                file_inputs.nth(1).set_input_files(str(cl_path.resolve()))
                uploaded_files.append(cl_path.name)
            except Exception:
                pass

        print("\n=== HUMAN-IN-THE-LOOP REVIEW ===")
        print(f"Pre-filled fields : {filled_fields or ['none detected yet — navigate to Apply form']}")
        print(f"Uploaded PDFs     : {uploaded_files or ['upload manually from output folder']}")
        print(f"CV PDF path       : {artifacts.cv_pdf}")
        print(f"Cover Letter PDF  : {artifacts.cl_pdf}")
        print("Review the browser window, complete any screening questions/CAPTCHA, and click Submit.")
        input("Press ENTER here when finished to close the copilot browser...")
        context.close()

    return {"filled_fields": filled_fields, "uploaded_files": uploaded_files}
