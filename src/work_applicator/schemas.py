"""Strict Pydantic v2 schemas for Gemini structured outputs and guardrail reports."""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


PortalType = Literal[
    "Hiredly",
    "JobStreet",
    "LinkedIn",
    "Greenhouse",
    "Lever",
    "Workday",
    "Enterprise Portal",
    "Direct",
]

FitVerdict = Literal["STRONG_FIT", "GOOD_FIT", "STRETCH_FIT", "SKIP"]
Severity = Literal["ERROR", "WARNING"]


class JobPosting(BaseModel):
    """Structured representation of an extracted job description."""

    company_name: str = Field(..., description="Clean company name without suffixes like '(Filtered Out)'.")
    job_title: str = Field(..., description="Exact role title from the job posting.")
    location: str = Field(default="Kuala Lumpur, Malaysia", description="Job city/country or Remote.")
    portal_type: PortalType = Field(default="Direct", description="Detected job board or ATS portal.")
    source_url: str = Field(default="", description="Original job posting URL if provided.")
    extracted_keywords: List[str] = Field(
        default_factory=list,
        description="8-15 concrete technical, domain, and workflow keywords from the JD.",
    )
    required_skills: List[str] = Field(
        default_factory=list,
        description="Core skills explicitly required in the JD.",
    )
    nice_to_have_skills: List[str] = Field(
        default_factory=list,
        description="Optional/preferred skills mentioned in the JD.",
    )


class FitAnalysis(BaseModel):
    """Honest role-fit scoring strictly grounded against verified candidate skills."""

    fit_score_pct: int = Field(..., ge=0, le=100, description="Honest 0-100 role alignment score.")
    fit_verdict: FitVerdict = Field(..., description="Overall application recommendation.")
    selected_track: str = Field(
        ...,
        description="Chosen vault track: '1. AI Automation & Workflow Engineer' or '2. Applied AI & Junior AI Engineer'.",
    )
    matched_verified_skills: List[str] = Field(
        default_factory=list,
        description="JD skills that are genuinely verified in master_profile.json.",
    )
    honest_skill_gaps: List[str] = Field(
        default_factory=list,
        description="JD skills the candidate does NOT currently have (e.g. SQL, Power BI, Kubernetes).",
    )
    reasoning: str = Field(..., description="2-3 concise sentences explaining fit and positioning.")


class ExperienceItem(BaseModel):
    """Single verified employment entry."""

    title: str
    company: str
    location: str
    dates: str
    bullets: List[str] = Field(..., min_length=2, max_length=6)


class ProjectItem(BaseModel):
    """Single verified portfolio project."""

    title: str
    stack: str
    dates: str = ""
    bullets: List[str] = Field(..., min_length=1, max_length=3)


class TailoredCV(BaseModel):
    """ATS-safe tailored resume strictly grounded in verified experience."""

    headline: str = Field(..., description="Single-line role headline aligned to the target JD.")
    summary: str = Field(..., description="3-sentence honest professional summary grounded in verified facts.")
    skills: List[str] = Field(
        ...,
        min_length=3,
        max_length=5,
        description="Categorized skill lines ('Category: skill1, skill2, ...') containing ONLY verified skills.",
    )
    experience: List[ExperienceItem] = Field(..., min_length=2, max_length=2)
    projects: List[ProjectItem] = Field(..., min_length=2, max_length=4)


class TailoredCoverLetter(BaseModel):
    """Concise, non-generic cover letter aligned to the target company and role."""

    recipient_line: str = Field(..., description="e.g. 'Hiring & Recruitment Team — Company Name'")
    subject_line: str = Field(..., description="e.g. 'RE: APPLICATION FOR AI AUTOMATION ENGINEER — MUHAMMAD IZRAF ZUHDI ZULKEPLI'")
    opening_hook: str
    systems_paragraph: str
    value_bridge_intro: str
    proof_points: List[str] = Field(..., min_length=3, max_length=3)
    closing_paragraph: str


class OutreachPack(BaseModel):
    """Ready-to-send LinkedIn and recruiter outreach messages."""

    hiring_manager_note: str = Field(
        ...,
        description="LinkedIn connection invite note strictly under 300 characters.",
    )
    recruiter_inmail: str = Field(..., description="Short, natural message for Internal Talent Acquisition.")
    headhunter_pitch: str = Field(..., description="Short pitch tailored to KL/PJ specialist tech recruiters.")


class TailoredApplicationPackage(BaseModel):
    """Complete structured output returned by the Gemini tailoring engine."""

    job: JobPosting
    fit: FitAnalysis
    cv: TailoredCV
    cover_letter: TailoredCoverLetter
    outreach: OutreachPack


class GuardrailViolation(BaseModel):
    """Single rule violation detected by the deterministic post-generation validator."""

    rule: str
    severity: Severity
    field: str
    detail: str


class GuardrailReport(BaseModel):
    """Audit report produced after validating a tailored application package."""

    passed: bool
    violations: List[GuardrailViolation] = Field(default_factory=list)
    ats_keyword_coverage_pct: int = Field(default=0, ge=0, le=100)
    matched_keywords: List[str] = Field(default_factory=list)
    missing_keywords: List[str] = Field(default_factory=list)
    unique_action_verbs_ok: bool = True
    hiring_manager_note_chars: int = 0
    attempts_used: int = 1
    source_mode: Optional[str] = None
