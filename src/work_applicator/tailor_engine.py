"""Gemini structured-output tailoring engine with guardrail self-correction loop.

Supports two execution modes:
- Live Gemini mode: Calls Google GenAI SDK (`google-genai`) with `response_schema=TailoredApplicationPackage`,
  validates output deterministically via `guardrails.validate_package()`, and retries with targeted repair
  instructions if any rule fails.
- Deterministic dry-run mode (`dry_run=True`): Selects the optimal AI track from `master_profile.json`,
  extracts keywords/gaps honestly without API calls, and validates through the exact same guardrails.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from work_applicator.config import Settings
from work_applicator.guardrails import format_repair_prompt, validate_package
from work_applicator.schemas import (
    ExperienceItem,
    FitAnalysis,
    GuardrailReport,
    JobPosting,
    OutreachPack,
    PortalType,
    ProjectItem,
    TailoredApplicationPackage,
    TailoredCV,
    TailoredCoverLetter,
)

SYSTEM_PROMPT = """You are an expert AI Career & Resume Engineering Agent for Muhammad Izraf Zuhdi Zulkepli.
Your job is to read a raw Job Description (JD) and produce a strictly truthful, ATS-optimized application package
(CV, Cover Letter, and LinkedIn Outreach messages) grounded 100% in the candidate's verified `master_profile.json`.

ABSOLUTE ZERO-HALLUCINATION RULES (VIOLATION = AUTOMATIC REJECTION):
1. NEVER invent, imply, or mention ANY skill in `guardrail_rules.forbidden_skills` (especially SQL, Power BI, Tableau,
   PostgreSQL, MySQL, Snowflake, BigQuery, PyTorch, TensorFlow, Kubernetes, Spark, Airflow, dbt, SAP FICO) in the CV,
   Cover Letter, or Outreach messages — EVEN IF THE JOB DESCRIPTION REQUIRES THEM.
   Instead, honestly list those missing skills inside `fit.honest_skill_gaps`.
2. NEVER invent numbers, percentages, record counts, table counts, or monetary volumes.
   The ONLY verified metrics you may use are:
   - "4–6 hour" manual workflow cut to "15–60 minutes"
   - "~80%" / "80%" reduction in manual operational errors
   - "4 operational databases" synced to master production database
   - "14/14 golden eval cases" on LedgerGate multimodal intake evaluation suite
   - "nearly 3 years" of fintech experience at CapBay
3. IMMUTABLE EMPLOYMENT HISTORY — copy employer names and dates verbatim:
   - Role 1: Credit Data Executive | CapBay | Kuala Lumpur, Malaysia | Sep 2023 - May 2026
   - Role 2: Credit Risk & Operations Intern | CapBay | Kuala Lumpur, Malaysia | Apr 2023 - Aug 2023
   NEVER change dates (e.g., never write Oct 2026 or Jun 2026) and NEVER add unverified employers.
4. TRACK SELECTION:
   Choose either:
   - "1. AI Automation & Workflow Engineer" (for workflow automation, ops automation, AI agent/tool integration, n8n/API roles)
   - "2. Applied AI & Junior AI Engineer" (for Python, FastAPI, LLM app development, software-focused AI roles)
   You may select and blend the most relevant VERIFIED projects from `verified_projects` and truthfully rephrase
   verified CapBay/project bullets using JD terminology ONLY when accurate.
5. BULLET QUALITY:
   - Every CapBay Executive bullet MUST open with a unique strong action verb.
   - `outreach.hiring_manager_note` MUST be natural, concise, and STRICTLY <= 300 characters.
   - Never leave placeholder tokens like "[Company]" or "SME / Local Entity (Filtered Out)" in job metadata.
"""


KNOWN_VERIFIED_KEYWORDS = [
    "python",
    "fastapi",
    "javascript",
    "google apps script",
    "apps script",
    "rest api",
    "rest apis",
    "api",
    "apis",
    "json",
    "llm",
    "llms",
    "generative ai",
    "ai automation",
    "workflow automation",
    "process automation",
    "prompt engineering",
    "agentic",
    "ai agents",
    "automation",
    "document automation",
    "document understanding",
    "google workspace",
    "react",
    "electron",
    "vite",
    "playwright",
    "pydantic",
    "structured output",
    "structured outputs",
    "guardrails",
    "self-correction",
    "evaluation",
    "data governance",
    "ai governance",
    "human review",
    "audit logging",
    "control testing",
    "fintech",
    "financial services",
    "credit risk",
    "kyc",
    "jira",
    "excel",
    "gemini",
    "claude",
    "openai",
    "vibe coding",
    "github",
    "rag",
    "hybrid rag",
    "embeddings",
    "bm25",
    "multimodal",
    "docker",
    "docker compose",
    "webhooks",
    "webhook",
    "hitl",
    "human-in-the-loop",
    "next.js",
    "nextjs",
    "opencv",
    "ffmpeg",
    "whisper",
    "faster-whisper",
    "evals",
    "model failover",
    "pymupdf",
    "pii masking",
    "redaction",
    "pdpa",
    "aes-256",
    "contract review",
    "prompt-injection",
    "encryption",
]

KNOWN_GAP_KEYWORDS = [
    "sql",
    "postgresql",
    "mysql",
    "power bi",
    "tableau",
    "sap",
    "pytorch",
    "tensorflow",
    "kubernetes",
    "spark",
    "airflow",
    "dbt",
    "aws",
    "azure",
    "gcp",
    "n8n",
    "langchain",
    "langgraph",
    "langsmith",
    "vector database",
    "redis",
    "mlops",
    "fine-tuning",
    "mcp",
]

SENIORITY_BLOCKLIST = (
    "senior manager",
    "manager/senior manager",
    "lead ai",
    "lead engineer",
    "principal ",
    "staff ",
    "director",
    "head of",
    "vp ",
    "vice president",
)


def detect_portal_type(url: str) -> PortalType:
    """Detect job portal / ATS type from a job URL."""
    u = (url or "").lower()
    if "hiredly.com" in u:
        return "Hiredly"
    if "jobstreet" in u or "seek.com" in u:
        return "JobStreet"
    if "linkedin.com" in u:
        return "LinkedIn"
    if "greenhouse.io" in u:
        return "Greenhouse"
    if "lever.co" in u:
        return "Lever"
    if "myworkdayjobs.com" in u or "workday" in u:
        return "Workday"
    if u.startswith("http"):
        return "Enterprise Portal"
    return "Direct"


def _heuristic_extract_job_metadata(
    raw_jd_text: str,
    source_url: str = "",
    company_override: str = "",
    title_override: str = "",
    location_override: str = "",
) -> JobPosting:
    """Clean deterministic parser for dry-run mode and metadata pre-hints."""
    lines = [ln.strip() for ln in raw_jd_text.splitlines() if ln.strip()]
    company = company_override.strip()
    title = title_override.strip()
    location = location_override.strip()

    for ln in lines[:12]:
        low = ln.lower()
        if not company and low.startswith("company:"):
            company = ln.split(":", 1)[1].strip()
        elif not title and (low.startswith("role:") or low.startswith("job title:") or low.startswith("title:")):
            title = ln.split(":", 1)[1].strip()
        elif not location and low.startswith("location:"):
            location = ln.split(":", 1)[1].strip()

    if not title and lines:
        first = lines[0]
        if " - " in first and not company:
            parts = [p.strip() for p in first.split(" - ", 1)]
            title, company = parts[0], parts[1]
        elif " at " in first.lower() and not company:
            idx = first.lower().find(" at ")
            title, company = first[:idx].strip(), first[idx + 4 :].strip()
        else:
            title = first[:90]

    company = company or "Target Company"
    title = title or "AI Automation Engineer"
    location = location or "Kuala Lumpur, Malaysia"

    jd_lower = raw_jd_text.lower()
    matched_verified: List[str] = []
    matched_gaps: List[str] = []
    for kw in KNOWN_VERIFIED_KEYWORDS:
        if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", jd_lower):
            if kw not in matched_verified:
                matched_verified.append(kw)
    for kw in KNOWN_GAP_KEYWORDS:
        if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", jd_lower):
            if kw not in matched_gaps:
                matched_gaps.append(kw)

    extracted = matched_verified[:16] + matched_gaps
    return JobPosting(
        company_name=company,
        job_title=title,
        location=location,
        portal_type=detect_portal_type(source_url),
        source_url=source_url,
        extracted_keywords=extracted,
        required_skills=matched_verified[:10],
        nice_to_have_skills=matched_gaps[:10],
    )


def _tailor_offline_deterministic(
    raw_jd_text: str,
    master_profile: Dict[str, Any],
    source_url: str = "",
    company_override: str = "",
    title_override: str = "",
    location_override: str = "",
) -> Tuple[TailoredApplicationPackage, GuardrailReport]:
    """Deterministic zero-API tailoring mode for testing, offline previews, and CI."""
    job = _heuristic_extract_job_metadata(
        raw_jd_text=raw_jd_text,
        source_url=source_url,
        company_override=company_override,
        title_override=title_override,
        location_override=location_override,
    )
    jd_lower = raw_jd_text.lower()

    # Decide between Track 1 (AI Automation & Workflow) vs Track 2 (Applied AI & Junior AI Eng)
    eng_signals = sum(
        1 for kw in ("fastapi", "python", "llm", "agent", "rag", "software", "backend", "ai engineer", "sdk")
        if kw in jd_lower
    )
    auto_signals = sum(
        1 for kw in ("automation", "workflow", "operations", "apps script", "n8n", "zapier", "make", "process", "intake")
        if kw in jd_lower
    )
    selected_track = (
        "2. Applied AI & Junior AI Engineer"
        if eng_signals > auto_signals
        else "1. AI Automation & Workflow Engineer"
    )
    track_cfg = master_profile["tracks"][selected_track]

    forbidden = set(k.lower() for k in master_profile["guardrail_rules"]["forbidden_skills"])
    matched_verified = [
        kw for kw in job.extracted_keywords
        if kw.lower() in KNOWN_VERIFIED_KEYWORDS and kw.lower() not in forbidden
    ]
    honest_gaps = [
        kw for kw in job.extracted_keywords
        if kw.lower() in forbidden or kw.lower() in KNOWN_GAP_KEYWORDS
    ]

    # Collapse grouped ecosystems (e.g. aws/azure/gcp or langchain/langgraph) so bonus lists don't triple-penalize
    cloud_set = {"aws", "azure", "gcp"}
    lc_set = {"langchain", "langgraph", "langsmith"}
    effective_gap_units = 0.0
    saw_cloud = False
    saw_lc = False
    for g in honest_gaps:
        gl = g.lower()
        if gl in cloud_set:
            if not saw_cloud:
                effective_gap_units += 0.5
                saw_cloud = True
        elif gl in lc_set:
            if not saw_lc:
                effective_gap_units += 0.5
                saw_lc = True
        else:
            effective_gap_units += 0.5

    weighted_denom = len(matched_verified) + effective_gap_units
    raw_score = round((len(matched_verified) / weighted_denom) * 100) if weighted_denom > 0 else 45

    # Penalize severe mismatches: Lead/Manager seniority, non-KL on-site (e.g. Johor Bahru), or SAP/shopfloor roles
    title_low = job.job_title.lower()
    loc_low = f"{job.location} {raw_jd_text[:500]}".lower()
    penalty_reasons: List[str] = []
    if any(marker in title_low for marker in SENIORITY_BLOCKLIST):
        raw_score = min(raw_score, 35)
        penalty_reasons.append("Senior/Lead/Manager title mismatch")
    if ("johor bahru" in loc_low or "penang" in loc_low) and "remote position: no" in jd_lower:
        raw_score = min(raw_score, 30)
        penalty_reasons.append("Non-KL/Selangor on-site role")
    if ("shop floor" in jd_lower or "shopfloor" in jd_lower) and "sap" in jd_lower:
        raw_score = min(raw_score, 25)
        penalty_reasons.append("Manufacturing/SAP shopfloor role rather than AI engineering")

    fit_score = max(15, min(95, raw_score))
    if fit_score >= 80:
        verdict = "STRONG_FIT"
    elif fit_score >= 60:
        verdict = "GOOD_FIT"
    elif fit_score >= 45:
        verdict = "STRETCH_FIT"
    else:
        verdict = "SKIP"

    # Dynamically prioritize the top 3-4 most relevant verified projects based on JD keywords
    project_map = {p["id"]: p for p in master_profile["verified_projects"]}
    ordered_pids = list(track_cfg["default_project_ids"])
    if any(k in jd_lower for k in ("privacy", "pdpa", "security", "compliance", "contract", "legal", "redaction", "pii")):
        ordered_pids = ["clauseguard", "ledgergate", "work_applicator", "clipagent"]
    elif any(k in jd_lower for k in ("agentic", "guardrail", "harness", "self-correction", "structured output")):
        ordered_pids = ["ledgergate", "clauseguard", "work_applicator", "clipagent"]
    elif any(k in jd_lower for k in ("document", "intake", "workflow", "process automation", "fintech", "rag")):
        ordered_pids = ["ledgergate", "clauseguard", "work_applicator", "clipagent"]
    elif any(k in jd_lower for k in ("video", "audio", "multimodal", "next.js", "opencv", "whisper", "ffmpeg")):
        ordered_pids = ["clipagent", "clauseguard", "ledgergate", "work_applicator"]
    chosen_projects = [
        ProjectItem(
            title=project_map[pid]["title"],
            stack=project_map[pid]["stack"],
            dates=project_map[pid].get("dates", ""),
            bullets=project_map[pid]["bullets"],
        )
        for pid in ordered_pids
        if pid in project_map
    ]

    # Tailor headline & summary focus sentence honestly to the target role/company domain
    focus_tail = "building reliable LLM-assisted automation systems, Python/FastAPI tools, and intelligent operational workflows."
    headline_focus = "Python, FastAPI, JavaScript & AI Workflow Automation"
    if any(k in jd_lower for k in ("agentic", "autonomous", "harness", "loop engineering")):
        focus_tail = "engineering agentic Python workflows, deterministic execution guardrails, structured outputs, and self-correcting LLM automation systems."
        headline_focus = "Python, Structured LLM Workflows, Execution Guardrails & Agentic Automation"
    elif any(k in jd_lower for k in ("financial services", "fintech", "vibe coding")):
        focus_tail = "scaling financial services workflow automation, LLM API integrations (Gemini, Claude, OpenAI), and rapid production AI tooling."
        headline_focus = "FinTech Automation, Python, FastAPI & Production LLM Workflows"
    elif any(k in jd_lower for k in ("regional", "governance", "human review", "document understanding")):
        focus_tail = "integrating LLM APIs, structured outputs, document automation, and human-in-the-loop AI governance across operational business systems."
        headline_focus = "Python, JavaScript, REST APIs, Structured LLM Outputs & AI Governance"

    tailored_summary = (
        f"AI automation and workflow builder holding a BSc (Hons.) in Actuarial Science with nearly 3 years of "
        f"experience in fintech operations at CapBay. Engineered production JavaScript and Google Apps Script pipelines "
        f"across Gmail, Sheets, Docs, and Drive that cut a 4–6 hour disbursement workflow down to 15–60 minutes and "
        f"reduced manual errors by ~80%. Focused on {focus_tail}"
    )

    experience_items = [
        ExperienceItem(
            title=exp["title"],
            company=exp["company"],
            location=exp["location"],
            dates=exp["dates"],
            bullets=exp["verified_facts"],
        )
        for exp in master_profile["verified_experience"]
    ]

    cv = TailoredCV(
        headline=f"{job.job_title}  |  {headline_focus}",
        summary=tailored_summary,
        skills=track_cfg["skills"],
        experience=experience_items,
        projects=chosen_projects,
    )

    candidate_name = master_profile["candidate"]["full_name"].upper()
    cover_letter = TailoredCoverLetter(
        recipient_line=f"Hiring & Recruitment Team — {job.company_name}",
        subject_line=f"RE: APPLICATION FOR {job.job_title.upper()} — {candidate_name}",
        opening_hook=(
            f"Reliable AI and workflow automation starts with understanding messy business operations and "
            f"turning manual bottlenecks into auditable software. With a BSc (Hons.) in Actuarial Science and "
            f"nearly 3 years automating fintech workflows at CapBay, I am applying for the {job.job_title} role at "
            f"{job.company_name}."
        ),
        systems_paragraph=(
            "At CapBay, I built an end-to-end JavaScript and Google Apps Script pipeline across Gmail, Sheets, Docs, "
            "and Drive that cut a 4–6 hour P2P disbursement and Investment Memo workflow down to 15–60 minutes while "
            "reducing manual operational errors by ~80%. Beyond corporate operations, I build Python/FastAPI services, "
            "guardrailed Gemini structured-output workflows, and cross-platform desktop applications."
        ),
        value_bridge_intro=(
            f"My hands-on automation and engineering experience aligns directly with {job.company_name}'s needs for "
            f"the {job.job_title} position:"
        ),
        proof_points=[
            "Production Workflow Automation: Engineered automated intake, dynamic parsing, deduplication, and audit logging across Gmail, Sheets, Docs, and Drive at CapBay (cutting a 4–6 hour cycle to 15–60 minutes and reducing manual errors by ~80%).",
            "Multimodal AI, Hybrid RAG & Privacy-First Systems: Shipped LedgerGate (Gemini multimodal extraction, BM25 + embeddings Policy RAG, Dockerized HITL inbox, 14/14 golden evals) and ClauseGuard (PDPA 2024 contract review, deterministic PII masking, local PyMuPDF redaction, AES-256-GCM vault).",
            "Full-Stack AI & Guardrailed Agents: Built ClipAgent (Next.js, FastAPI, faster-whisper, FFmpeg, OpenCV active-speaker crop) and Work Applicator v3.0 (guardrailed structured-output pipeline).",
        ],
        closing_paragraph=(
            f"I thrive in structured, high-ownership environments where practical engineering and measurable "
            f"workflow automation deliver immediate ROI. I am immediately available in KL/PJ and would welcome the "
            f"opportunity to discuss how I can contribute to {job.company_name}."
        ),
    )

    hm_note = (
        f"Hi [Name], I applied for {job.job_title} at {job.company_name}. At CapBay I automated a 4-6 hr "
        f"fintech workflow to 15-60 mins (~80% fewer errors) in JS/Apps Script, and I build Python/FastAPI & "
        f"LLM automation tools. Would love to connect!"
    )
    if len(hm_note) > 295:
        hm_note = (
            f"Hi [Name], applied for {job.job_title} at {job.company_name}. Automated a 4-6 hr CapBay workflow "
            f"to 15-60 mins (~80% fewer errors) and build Python/FastAPI & LLM tools. Would love to connect!"
        )[:295]

    outreach = OutreachPack(
        hiring_manager_note=hm_note,
        recruiter_inmail=(
            f"Hi [TA Name],\n\n"
            f"I recently applied for the {job.job_title} opening at {job.company_name} via {job.portal_type}. "
            f"With a BSc (Hons.) in Actuarial Science, nearly 3 years automating financial operations at CapBay "
            f"(cutting a 4–6 hour workflow to 15–60 minutes and manual errors by ~80%), and hands-on Python, FastAPI, "
            f"JavaScript, and LLM workflow builds, I'd welcome a quick chat if my profile fits what the team needs.\n\n"
            f"Best regards,\nMuhammad Izraf Zuhdi"
        ),
        headhunter_pitch=(
            f"Hi [Recruiter Name],\n\n"
            f"I'm targeting AI Automation and Applied AI roles in KL/PJ (such as {job.job_title} at "
            f"{job.company_name} or similar regional hubs). Snapshot: BSc Actuarial Science + nearly 3 yrs at CapBay "
            f"automating fintech operations (~80% fewer manual errors) + hands-on Python/FastAPI, JavaScript, and "
            f"guardrailed LLM workflows. Immediately available — happy to share live demos and my tailored CV."
        ),
    )

    gap_note = (
        f" Honest gaps noted (never added to CV): {', '.join(honest_gaps)}."
        if honest_gaps
        else " No major unverified skill gaps detected."
    )
    penalty_note = f" Auto-filter flags: {'; '.join(penalty_reasons)}." if penalty_reasons else ""
    fit = FitAnalysis(
        fit_score_pct=fit_score,
        fit_verdict=verdict,  # type: ignore[arg-type]
        selected_track=selected_track,
        matched_verified_skills=matched_verified,
        honest_skill_gaps=honest_gaps,
        reasoning=(
            f"Selected '{selected_track}' based on JD technical/workflow signals. "
            f"Strong alignment on verified skills ({', '.join(matched_verified[:6]) or 'workflow automation'}).{gap_note}{penalty_note}"
        ),
    )

    pkg = TailoredApplicationPackage(
        job=job,
        fit=fit,
        cv=cv,
        cover_letter=cover_letter,
        outreach=outreach,
    )
    report = validate_package(pkg, master_profile)
    report.attempts_used = 1
    report.source_mode = "deterministic_dry_run"
    return pkg, report


def tailor_application(
    raw_jd_text: str,
    master_profile: Dict[str, Any],
    settings: Settings,
    source_url: str = "",
    company_override: str = "",
    title_override: str = "",
    location_override: str = "",
    dry_run: bool = False,
    max_attempts: int = 3,
) -> Tuple[TailoredApplicationPackage, GuardrailReport]:
    """Tailor CV, Cover Letter, and Outreach Pack using Gemini Structured Outputs + Guardrail Loop."""
    if dry_run or not settings.gemini_api_key or settings.gemini_api_key == "your_gemini_api_key_here":
        if not dry_run:
            raise RuntimeError(
                "GEMINI_API_KEY is missing in .env. Set GEMINI_API_KEY for live Gemini tailoring, "
                "or pass --dry-run to test the offline deterministic pipeline."
            )
        return _tailor_offline_deterministic(
            raw_jd_text=raw_jd_text,
            master_profile=master_profile,
            source_url=source_url,
            company_override=company_override,
            title_override=title_override,
            location_override=location_override,
        )

    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK is not installed. Run: pip install -r requirements.txt"
        ) from exc

    client = genai.Client(api_key=settings.gemini_api_key)

    hints = {
        "source_url": source_url,
        "detected_portal": detect_portal_type(source_url),
        "company_override": company_override,
        "title_override": title_override,
        "location_override": location_override,
    }
    base_user_prompt = (
        "## VERIFIED CANDIDATE MASTER PROFILE (SOURCE OF TRUTH)\n"
        f"{json.dumps(master_profile, indent=2, ensure_ascii=False)}\n\n"
        "## METADATA HINTS (USE OVERRIDES IF NON-EMPTY)\n"
        f"{json.dumps(hints, indent=2, ensure_ascii=False)}\n\n"
        "## TARGET JOB DESCRIPTION\n"
        f"{raw_jd_text.strip()}\n\n"
        "Produce the complete TailoredApplicationPackage JSON strictly adhering to all zero-hallucination rules."
    )

    contents: List[str] = [base_user_prompt]
    last_pkg: Optional[TailoredApplicationPackage] = None
    last_report: Optional[GuardrailReport] = None

    for attempt in range(1, max_attempts + 1):
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=TailoredApplicationPackage,
            ),
        )

        if response.parsed is not None and isinstance(response.parsed, TailoredApplicationPackage):
            pkg = response.parsed
        else:
            pkg = TailoredApplicationPackage.model_validate_json(response.text)

        # Preserve explicit CLI overrides & source URL
        if source_url and not pkg.job.source_url:
            pkg.job.source_url = source_url
        if company_override:
            pkg.job.company_name = company_override
        if title_override:
            pkg.job.job_title = title_override
        if location_override:
            pkg.job.location = location_override

        report = validate_package(pkg, master_profile)
        report.attempts_used = attempt
        report.source_mode = f"gemini:{settings.gemini_model}"

        last_pkg, last_report = pkg, report
        if report.passed:
            return pkg, report

        # Feed deterministic guardrail errors back into the next retry
        contents.append(pkg.model_dump_json())
        contents.append(format_repair_prompt(report))

    assert last_pkg is not None and last_report is not None
    return last_pkg, last_report
