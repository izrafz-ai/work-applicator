"""Deterministic zero-hallucination validator & ATS quality checker.

Runs AFTER every LLM generation (and offline dry-run) to guarantee:
1. Zero forbidden/unverified skills (e.g. SQL, Power BI, Tableau, SAP FICO) leak into CV/CL/Outreach.
2. Zero legacy/fabricated claims or dates (e.g. Oct 2026, 14 tables, 520 clients) appear.
3. Exact verified CapBay employment dates remain immutable.
4. No invented percentage metrics slip into bullets.
5. LinkedIn Hiring Manager connection note stays strictly <= 300 characters.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

from work_applicator.schemas import (
    GuardrailReport,
    GuardrailViolation,
    TailoredApplicationPackage,
)

# Percentages explicitly verified in Izraf's production CapBay record (~80% fewer errors).
VERIFIED_PERCENTAGES: Set[str] = {"80%"}


def _collect_outbound_fields(pkg: TailoredApplicationPackage) -> List[Tuple[str, str]]:
    """Collect every text field sent externally to an employer or recruiter."""
    fields: List[Tuple[str, str]] = [
        ("cv.headline", pkg.cv.headline),
        ("cv.summary", pkg.cv.summary),
    ]
    for idx, line in enumerate(pkg.cv.skills, 1):
        fields.append((f"cv.skills[{idx}]", line))
    for exp_idx, exp in enumerate(pkg.cv.experience, 1):
        fields.append((f"cv.experience[{exp_idx}].header", f"{exp.title} | {exp.company} | {exp.dates}"))
        for b_idx, bullet in enumerate(exp.bullets, 1):
            fields.append((f"cv.experience[{exp_idx}].bullet[{b_idx}]", bullet))
    for proj_idx, proj in enumerate(pkg.cv.projects, 1):
        fields.append((f"cv.projects[{proj_idx}].header", f"{proj.title} | {proj.stack}"))
        for b_idx, bullet in enumerate(proj.bullets, 1):
            fields.append((f"cv.projects[{proj_idx}].bullet[{b_idx}]", bullet))

    fields.extend(
        [
            ("cover_letter.recipient_line", pkg.cover_letter.recipient_line),
            ("cover_letter.subject_line", pkg.cover_letter.subject_line),
            ("cover_letter.opening_hook", pkg.cover_letter.opening_hook),
            ("cover_letter.systems_paragraph", pkg.cover_letter.systems_paragraph),
            ("cover_letter.value_bridge_intro", pkg.cover_letter.value_bridge_intro),
            ("cover_letter.closing_paragraph", pkg.cover_letter.closing_paragraph),
        ]
    )
    for idx, pt in enumerate(pkg.cover_letter.proof_points, 1):
        fields.append((f"cover_letter.proof_points[{idx}]", pt))

    fields.extend(
        [
            ("outreach.hiring_manager_note", pkg.outreach.hiring_manager_note),
            ("outreach.recruiter_inmail", pkg.outreach.recruiter_inmail),
            ("outreach.headhunter_pitch", pkg.outreach.headhunter_pitch),
        ]
    )
    return fields


def _contains_term(text: str, term: str) -> bool:
    """Case-insensitive match using word boundaries so 'sql' catches SQL/MySQL safely."""
    escaped = re.escape(term.strip())
    # Allow matching 'sql' inside 'postgresql'/'mysql' as well as standalone 'SQL'
    if term.strip().lower() == "sql":
        return bool(re.search(r"\b[a-z]*sql[a-z]*\b", text, flags=re.IGNORECASE))
    return bool(re.search(rf"(?<!\w){escaped}(?!\w)", text, flags=re.IGNORECASE))


def validate_package(
    pkg: TailoredApplicationPackage,
    master_profile: Dict[str, Any],
) -> GuardrailReport:
    """Validate an application package against strict ground-truth rules."""
    rules = master_profile.get("guardrail_rules", {})
    forbidden_skills: List[str] = rules.get("forbidden_skills", [])
    forbidden_claims: List[str] = rules.get("forbidden_fabricated_claims", [])
    required_dates: Dict[str, str] = rules.get("required_employment_dates", {})

    violations: List[GuardrailViolation] = []
    outbound_fields = _collect_outbound_fields(pkg)

    # 1. Forbidden unverified skills check
    for field_name, text in outbound_fields:
        for skill in forbidden_skills:
            if _contains_term(text, skill):
                violations.append(
                    GuardrailViolation(
                        rule="FORBIDDEN_UNVERIFIED_SKILL",
                        severity="ERROR",
                        field=field_name,
                        detail=f"Contains unverified skill '{skill}'. Remove completely.",
                    )
                )

    # 2. Forbidden legacy / fabricated claims check
    for field_name, text in outbound_fields:
        for claim in forbidden_claims:
            if _contains_term(text, claim):
                violations.append(
                    GuardrailViolation(
                        rule="FORBIDDEN_FABRICATED_CLAIM",
                        severity="ERROR",
                        field=field_name,
                        detail=f"Contains fabricated or outdated claim '{claim}'. Use verified facts only.",
                    )
                )

    # 3. Immutable CapBay employment dates & employer check
    exp_dates_combined = " | ".join(f"{e.company}: {e.dates}" for e in pkg.cv.experience)
    for role_key, expected_date in required_dates.items():
        if expected_date.lower() not in exp_dates_combined.lower():
            violations.append(
                GuardrailViolation(
                    rule="EMPLOYMENT_DATE_MISMATCH",
                    severity="ERROR",
                    field="cv.experience",
                    detail=f"Missing exact verified date '{expected_date}' for {role_key}.",
                )
            )
    for exp_idx, exp in enumerate(pkg.cv.experience, 1):
        if "capbay" not in exp.company.lower():
            violations.append(
                GuardrailViolation(
                    rule="UNVERIFIED_EMPLOYER",
                    severity="ERROR",
                    field=f"cv.experience[{exp_idx}].company",
                    detail=f"Unexpected employer '{exp.company}'. Only verified CapBay roles are permitted.",
                )
            )

    # 4. Percentage hallucination detector (only verified percentages allowed)
    for field_name, text in outbound_fields:
        for pct_match in re.findall(r"\b\d+(?:\.\d+)?%", text):
            if pct_match not in VERIFIED_PERCENTAGES:
                violations.append(
                    GuardrailViolation(
                        rule="UNVERIFIED_PERCENTAGE_METRIC",
                        severity="ERROR",
                        field=field_name,
                        detail=(
                            f"Found unverified percentage '{pct_match}'. "
                            f"Only verified percentages {sorted(VERIFIED_PERCENTAGES)} are allowed."
                        ),
                    )
                )

    # 5. Bad job title / company placeholder check (prevents old 'SME / Local Entity' bug)
    bad_title_markers = ("filtered out", "sme / local entity", "unknown company", "[company")
    for label, val in [("job.company_name", pkg.job.company_name), ("job.job_title", pkg.job.job_title)]:
        if not val.strip() or any(m in val.lower() for m in bad_title_markers):
            violations.append(
                GuardrailViolation(
                    rule="INVALID_JOB_METADATA",
                    severity="ERROR",
                    field=label,
                    detail=f"Invalid or placeholder value '{val}'. Extract clean company/title from JD.",
                )
            )

    # 6. LinkedIn connection note <= 300 chars
    hm_chars = len(pkg.outreach.hiring_manager_note)
    if hm_chars > 300:
        violations.append(
            GuardrailViolation(
                rule="LINKEDIN_NOTE_TOO_LONG",
                severity="ERROR",
                field="outreach.hiring_manager_note",
                detail=f"LinkedIn connection note is {hm_chars} chars (hard limit is 300).",
            )
        )

    # 7. Action verb uniqueness across CapBay Executive bullets (warning-level polish check)
    unique_verbs_ok = True
    if pkg.cv.experience:
        first_words = [
            re.sub(r"[^a-zA-Z]", "", b.strip().split()[0]).lower()
            for b in pkg.cv.experience[0].bullets
            if b.strip()
        ]
        if len(first_words) != len(set(first_words)):
            unique_verbs_ok = False
            violations.append(
                GuardrailViolation(
                    rule="DUPLICATE_ACTION_VERB",
                    severity="WARNING",
                    field="cv.experience[1].bullets",
                    detail="Two or more bullets open with the same action verb.",
                )
            )

    # 8. Honest ATS keyword coverage calculation (CV text only)
    cv_blob = " ".join(text for name, text in outbound_fields if name.startswith("cv.")).lower()
    matched_kw: List[str] = []
    missing_kw: List[str] = []
    for kw in pkg.job.extracted_keywords:
        cleaned = kw.strip()
        if not cleaned:
            continue
        if _contains_term(cv_blob, cleaned):
            matched_kw.append(cleaned)
        else:
            missing_kw.append(cleaned)

    total_kw = len(matched_kw) + len(missing_kw)
    coverage_pct = round((len(matched_kw) / total_kw) * 100) if total_kw > 0 else 100

    has_errors = any(v.severity == "ERROR" for v in violations)
    return GuardrailReport(
        passed=not has_errors,
        violations=violations,
        ats_keyword_coverage_pct=coverage_pct,
        matched_keywords=matched_kw,
        missing_keywords=missing_kw,
        unique_action_verbs_ok=unique_verbs_ok,
        hiring_manager_note_chars=hm_chars,
    )


def format_repair_prompt(report: GuardrailReport) -> str:
    """Build targeted feedback for the LLM self-correction retry loop."""
    errors = [v for v in report.violations if v.severity == "ERROR"]
    lines = [
        "Your previous JSON output failed deterministic zero-hallucination guardrails.",
        "Fix EVERY error below and regenerate the complete JSON object strictly following the schema:",
    ]
    for idx, err in enumerate(errors, 1):
        lines.append(f"{idx}. [{err.rule}] in `{err.field}`: {err.detail}")
    lines.append(
        "Reminder: NEVER include SQL, Power BI, or any unverified skill or fabricated number, "
        "even if the job description asks for it. List honest gaps inside `fit.honest_skill_gaps` only."
    )
    return "\n".join(lines)
