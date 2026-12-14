"""Configuration loader for Work Applicator v3.0."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - stdlib fallback when dotenv not installed
    load_dotenv = None


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
TEMPLATES_DIR = ROOT_DIR / "templates"
OUTPUT_DIR = ROOT_DIR / "output"

DEFAULT_SPREADSHEET_ID = ""
DEFAULT_CHROME_MAC = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _load_env_file(env_path: Path) -> None:
    """Load key=value pairs from .env without overriding existing environment vars."""
    if not env_path.exists():
        return
    if load_dotenv is not None:
        load_dotenv(env_path, override=False)
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Work Applicator."""

    root_dir: Path
    data_dir: Path
    templates_dir: Path
    output_dir: Path
    master_profile_path: Path
    qa_profile_path: Path
    gemini_api_key: str
    gemini_model: str
    google_sheets_id: str
    google_service_account_json: str
    chrome_binary_path: str
    browser_profile_dir: Path

    @classmethod
    def load(cls, root_dir: Path = ROOT_DIR) -> "Settings":
        _load_env_file(root_dir / ".env")
        data_dir = root_dir / "data"
        templates_dir = root_dir / "templates"
        output_dir = root_dir / "output"
        browser_dir_raw = os.getenv("BROWSER_PROFILE_DIR", ".chrome_profile")
        browser_profile_dir = (
            Path(browser_dir_raw)
            if Path(browser_dir_raw).is_absolute()
            else root_dir / browser_dir_raw
        )
        master_path = data_dir / "master_profile.json"
        if not master_path.exists():
            master_path = data_dir / "master_profile.example.json"
        qa_path = data_dir / "qa_profile.json"
        if not qa_path.exists():
            qa_path = data_dir / "qa_profile.example.json"
        return cls(
            root_dir=root_dir,
            data_dir=data_dir,
            templates_dir=templates_dir,
            output_dir=output_dir,
            master_profile_path=master_path,
            qa_profile_path=qa_path,
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
            google_sheets_id=os.getenv("GOOGLE_SHEETS_ID", DEFAULT_SPREADSHEET_ID).strip(),
            google_service_account_json=os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip(),
            chrome_binary_path=os.getenv("CHROME_BINARY_PATH", DEFAULT_CHROME_MAC).strip(),
            browser_profile_dir=browser_profile_dir,
        )


def load_json_file(path: Path) -> Dict[str, Any]:
    """Read a UTF-8 JSON file into a dictionary."""
    return json.loads(path.read_text(encoding="utf-8"))
