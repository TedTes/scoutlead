"""Website checks and the evidence criteria for each finding."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RUBRIC_VERSION = "v2"

Owner = Literal["code", "llm", "code_llm"]
CheckValue = Literal["pass", "partial", "fail", "unknown"]
CHECK_VALUES: tuple[str, ...] = ("pass", "partial", "fail", "unknown")


@dataclass(frozen=True)
class Category:
    key: str
    label: str


@dataclass(frozen=True)
class Check:
    id: str
    category: str
    label: str
    pass_rule: str
    partial_rule: str | None
    fail_rule: str
    owner: Owner


CATEGORIES: tuple[Category, ...] = (
    Category("trust", "Trust & proof"),
    Category("conversion", "Conversion"),
    Category("content", "Content & clarity"),
    Category("freshness", "Freshness"),
    Category("mobile", "Mobile"),
    Category("technical", "Technical & local SEO"),
)

CHECKS: tuple[Check, ...] = (
    # Trust & proof
    Check("T1", "trust", "Google rating shown",
          "Rating and review count visible on the homepage",
          "Only on another page, or rating without count", "Not shown", "code_llm"),
    Check("T2", "trust", "Review count up to date",
          "Shown count within 10% of Google's", "10-50% below Google",
          "More than 50% below, or no count shown", "code"),
    Check("T3", "trust", "Reviews are about this business",
          "All displayed reviews refer to this business", None,
          "Any displayed review names a different company", "llm"),
    Check("T4", "trust", "Named testimonials",
          "3+ customer quotes with a name", "1-2 named quotes",
          "None, or quotes without names", "llm"),
    Check("T5", "trust", "Licence / registration number",
          "Number shown (ESA, ECRA, TSSA, WSIB...)", "Only the word 'licensed'", "Nothing", "code_llm"),
    Check("T6", "trust", "Insurance stated", "'Insured' stated", None, "Not stated", "code_llm"),
    Check("T7", "trust", "Awards or memberships",
          "Shown, dated this year or last", "Shown, but older or undated", "None", "llm"),
    Check("T8", "trust", "Real job photos",
          "5+ photos clearly of their own jobs, crew or vehicles", "1-4 such photos",
          "0 (stock, AI or no photos)", "llm"),
    Check("T9", "trust", "People named",
          "Owner or staff named with role", "First name only", "No names", "llm"),
    Check("T10", "trust", "One business name",
          "Same name used throughout", None, "Mixed names", "llm"),
    # Conversion
    Check("C1", "conversion", "Tap-to-call on mobile",
          "tel: link visible in the first mobile screen",
          "Phone not tappable, or only below the fold", "No phone", "code"),
    Check("C2", "conversion", "Quote form",
          "Form on homepage or one click away, 3+ fields, submit button",
          "Only an email link or a contact page without a form", "None", "code_llm"),
    Check("C3", "conversion", "Hero call to action",
          "Action button in the first screen on desktop and mobile",
          "Only on one of them, or only in the nav/header", "None", "code_llm"),
    Check("C4", "conversion", "Response time or booking",
          "States a time ('reply in 1 hr', 'same-day') or online booking",
          "Vague ('24/7', 'fast service')", "Nothing", "llm"),
    Check("C5", "conversion", "Sticky mobile contact",
          "Call or quote button stays visible while scrolling on mobile", None, "None", "code"),
    Check("C6", "conversion", "Form asks the job type",
          "Service selector, options or photo upload", "Free text only", "No form", "code"),
    # Content & clarity
    Check("K1", "content", "Headline names trade and city",
          "Both in the H1 / hero headline", "One of the two", "Neither", "code_llm"),
    Check("K2", "content", "Homepage length",
          "300-2,500 words", "150-299 or 2,501-4,000", "Under 150 or over 4,000", "code"),
    Check("K3", "content", "Services described",
          "3+ services, each with 15+ words", "Names only", "No services", "llm"),
    Check("K4", "content", "Service areas", "3+ named areas", "One city only", "None", "llm"),
    Check("K5", "content", "No placeholder, typos or keyword stuffing",
          "None found", None, "Any found (quote each)", "code_llm"),
    Check("K6", "content", "Specific copy",
          "30%+ of sentences contain a place, name, number, product or year", "15-29%", "Under 15%", "llm"),
    # Freshness
    # A copyright year is weak evidence of when the site was last redesigned.
    Check("F1", "freshness", "Footer copyright year",
          "This year or last, or no year shown", None, "2+ years old", "code"),
    Check("F2", "freshness", "Broken links and images",
          "0 on homepage + contact page", "1-2", "3+", "code"),
    Check("F3", "freshness", "Out-of-date content",
          "No expired offers, past events, or award years that stop 2+ years ago", None,
          "Any found (quote)", "llm"),
    Check("F4", "freshness", "Recent activity",
          "Something dated in the last 12 months (post, project, offer)", "12-24 months",
          "Older or nothing dated", "llm"),
    # Mobile
    Check("M1", "mobile", "No sideways scrolling", "0 px overflow at phone width", "1-20 px", "Over 20 px", "code"),
    Check("M2", "mobile", "Header doesn't wrap or overlap",
          "Logo, nav and phone fit, nothing overlaps", None, "Wrapping or overlap", "llm"),
    Check("M4", "mobile", "Readable text", "Body text 16px+", "14-15px", "Under 14px", "code"),
    Check("M5", "mobile", "Tap target size",
          "10% or fewer of buttons/links under 44px", "10-25%", "Over 25%", "code"),
    # Technical & local SEO
    Check("S1", "technical", "HTTPS", "HTTPS works and http redirects to it",
          "HTTPS works, no redirect", "No HTTPS", "code"),
    Check("S2", "technical", "Name, address, phone match Google",
          "All three match", "Phone matches, others differ", "Phone differs", "code"),
    Check("S3", "technical", "LocalBusiness schema",
          "LocalBusiness-type schema", "Generic Organization schema", "None", "code"),
    Check("S4", "technical", "Title and meta description",
          "Title names trade and city, and a meta description is present", "One of the two", "Neither", "code"),
)

CHECKS_BY_ID: dict[str, Check] = {check.id: check for check in CHECKS}
