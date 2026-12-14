"""Multi-strategy Job Description (JD) extractor: local file, HTTP fetch, or Playwright Chrome."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup
import httpx


class HumanActionRequiredError(RuntimeError):
    """Raised when a job site requires manual login or presents an anti-bot/CAPTCHA gate."""


BOT_WALL_MARKERS = (
    "verify you are human",
    "captcha",
    "cloudflare",
    "attention required",
    "just a moment",
    "sign in to linkedin",
    "authwall",
)


def clean_html_to_text(html: str) -> str:
    """Strip scripts, styles, navigation boilerplate, and collapse whitespace into clean JD text."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "iframe"]):
        tag.decompose()
    raw = soup.get_text(separator="\n")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    non_empty = [ln for ln in lines if ln]
    return "\n".join(non_empty)


def _check_for_gate(text: str, url: str) -> None:
    low = text.lower()
    if len(text) < 400 and any(marker in low for marker in BOT_WALL_MARKERS):
        raise HumanActionRequiredError(
            f"The target page ({url}) requires login or shows an anti-bot/CAPTCHA gate. "
            "Open the posting in your browser, copy the JD text to a file, and run with --jd-file."
        )


def fetch_jd_via_http(url: str, timeout_seconds: float = 15.0) -> str:
    """Fetch a public job posting page over HTTP and extract clean readable text."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    with httpx.Client(follow_redirects=True, timeout=timeout_seconds, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        text = clean_html_to_text(resp.text)
    _check_for_gate(text, url)
    return text


def fetch_jd_via_playwright(url: str, profile_dir: Optional[Path] = None) -> str:
    """Extract rendered JD text from JS-heavy job boards using a persistent Chrome profile."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Install with: pip install playwright"
        ) from exc

    with sync_playwright() as p:
        if profile_dir is not None:
            profile_dir.mkdir(parents=True, exist_ok=True)
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel="chrome",
                headless=False,
            )
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(2500)
                html = page.content()
            finally:
                context.close()
        else:
            browser = p.chromium.launch(channel="chrome", headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(2500)
                html = page.content()
            finally:
                browser.close()

    text = clean_html_to_text(html)
    _check_for_gate(text, url)
    return text


def extract_jd(
    url: str = "",
    jd_file: Optional[Path] = None,
    jd_text: str = "",
    use_browser: bool = False,
    profile_dir: Optional[Path] = None,
) -> str:
    """Resolve raw JD text from direct text, local file, or live URL."""
    if jd_text.strip():
        return jd_text.strip()
    if jd_file is not None:
        return jd_file.read_text(encoding="utf-8").strip()
    if not url.strip():
        raise ValueError("Provide one of --url, --jd-file, or --jd-text.")

    if use_browser:
        return fetch_jd_via_playwright(url, profile_dir=profile_dir)

    text = fetch_jd_via_http(url)
    # Truncate huge pages to keep LLM prompts tight and cost-efficient
    return text[:18000]
