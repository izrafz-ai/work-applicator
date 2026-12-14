# Work Applicator v3.0 — Guardrailed LLM Job Application Pipeline

An end-to-end **AI Automation & Applied AI** workflow engine that extracts job descriptions, scores honest role fit, tailors ATS-safe CVs, cover letters, and LinkedIn outreach strictly from a verified knowledge base (`master_profile.json`), enforces **deterministic zero-hallucination guardrails with automatic self-correction**, renders clean PDFs, upserts tracker records in Google Sheets, and assists with application forms via a human-in-the-loop Playwright browser copilot.

## Architecture

```mermaid
flowchart LR
    JD["Job URL / JD Text"] --> EXT["JD Extractor (HTTP / Playwright)"]
    KB["Verified master_profile.json"] --> LLM["Gemini Structured Outputs (Pydantic)"]
    EXT --> LLM
    LLM --> GR{"Deterministic Guardrails\n(Zero Hallucination Check)"}
    GR -- "Violation Found" --> LLM
    GR -- "PASS" --> PDF["ATS HTML → PDF Renderer\n(Headless Chrome)"]
    GR -- "PASS" --> SHEETS["Google Sheets Upsert\n(APPLICATION_TRACKER + OUTREACH)"]
    PDF --> COPILOT["Playwright Form Copilot\n(Human-in-the-Loop Submit)"]
```

## Key AI Engineering Patterns Demonstrated
1. **Strict Structured Outputs (`google-genai` + Pydantic v2):** Enforces a typed `TailoredApplicationPackage` JSON schema so downstream PDF rendering and Sheets sync never break.
2. **Deterministic Zero-Hallucination Guardrails (`guardrails.py`):**
   - Blocks unverified skills (e.g., `SQL`, `Power BI`, `Kubernetes`) even when requested in the JD — logging them transparently inside `fit.honest_skill_gaps` instead.
   - Locks verified employment dates (`Sep 2023 - May 2026`, `Apr 2023 - Aug 2023`) and rejects invented percentages or legacy template claims.
   - Enforces LinkedIn's hard 300-character invite limit and clean job metadata.
3. **Self-Correction Retry Loop (`tailor_engine.py`):** Any guardrail violation automatically feeds a targeted repair prompt back to Gemini before rendering.
4. **Repeatable Eval Harness (`work-applicator eval`):** Runs edge-case JDs (including JDs asking for unverified skills) to verify 100% guardrail pass rates.
5. **Upsert CRM Sync (`sheets_sync.py`):** Updates existing `(Company, Role)` rows in `APPLICATION_TRACKER` instead of creating duplicate entries.
6. **Human-in-the-Loop Browser Copilot (`form_copilot.py`):** Pre-fills standard fields and uploads tailored PDFs in a persistent Chrome session while always pausing for human verification before final Submit.

---

## Quickstart

### 1. Create Environment & Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Optional Phase 2 (Playwright Form Copilot & direct gspread sync):
# pip install -r requirements-browser.txt
```

### 2. Configure `.env`
```bash
cp .env.example .env
# Add your GEMINI_API_KEY from https://aistudio.google.com/apikey
```

### 3. Run an Application (Offline Dry-Run or Live Gemini)
```bash
# Offline deterministic preview + real Chrome PDF generation (no API key needed)
PYTHONPATH=src .venv/bin/python -m work_applicator apply \
  --jd-file tests/fixtures/sample_jd_ai_automation.txt \
  --dry-run

# Live Gemini structured tailoring + PDF + Google Sheets sync
PYTHONPATH=src .venv/bin/python -m work_applicator apply \
  --url "https://my.jobstreet.com/job/..." \
  --sync-sheets

# With Playwright Form Copilot (pre-fills fields & PDF upload, pauses before Submit)
PYTHONPATH=src .venv/bin/python -m work_applicator apply \
  --url "https://boards.greenhouse.io/..." \
  --sync-sheets \
  --copilot
```

### 4. Run Batch Mode (Multiple Jobs at Once — e.g. Hiredly Search Page)
```bash
PYTHONPATH=src .venv/bin/python -m work_applicator batch \
  --input data/hiredly_batch_2026-12-14.json \
  --min-fit 55 \
  --sync-sheets
```

### 5. Run Guardrail Evals & Tests
```bash
PYTHONPATH=src .venv/bin/python -m work_applicator eval --dry-run
.venv/bin/pytest -v
```
