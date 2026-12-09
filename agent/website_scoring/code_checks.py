"""Deterministic rubric checks.

Each function turns captured page facts into one check result with evidence.  A
check returns ``unknown`` (with a reason) whenever the capture cannot support a
confident answer; for ``code_llm`` checks the model then fills the gap.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from website_scoring.scorecard import check_result, unknown

STOCK_IMAGE_HOSTS = (
    "shutterstock", "istockphoto", "gettyimages", "unsplash", "pexels", "depositphotos",
    "adobestock", "stock.adobe", "dreamstime", "123rf", "freepik", "pixabay", "bigstock",
)
PLACEHOLDER_PATTERNS = (
    r"lorem ipsum", r"\byour company( name)?\b", r"\[insert", r"sample text", r"\bplaceholder\b",
    r"this is a sample", r"edit this text", r"add your (text|content)",
)
LOCAL_BUSINESS_SCHEMA_TYPES = {
    "localbusiness", "homeandconstructionbusiness", "roofingcontractor", "plumber", "electrician",
    "hvacbusiness", "generalcontractor", "housepainter", "locksmith", "movingcompany",
    "professionalservice", "landscaper", "pestcontrol", "cleaningservice", "autorepair",
}
TRADE_TERMS = {
    "roof": ("roof", "roofer", "roofing", "shingle"),
    "plumb": ("plumb", "plumber", "plumbing", "drain"),
    "electric": ("electric", "electrician", "electrical"),
    "hvac": ("hvac", "heating", "cooling", "furnace", "air condition", "heat pump"),
    "paint": ("paint", "painter", "painting"),
    "clean": ("clean", "cleaning", "cleaner", "maid"),
    "landscap": ("landscap", "lawn", "garden"),
    "pest": ("pest", "extermin", "wildlife"),
    "garage": ("garage door",),
}
RATING_PATTERN = re.compile(r"\b([1-5]\.\d)\s*(?:/\s*5|out of 5|stars?|★)", re.I)
REVIEW_COUNT_PATTERN = re.compile(r"\b(\d{1,3}(?:,\d{3})*|\d+)\+?\s*(?:google\s+|verified\s+|5[- ]star\s+)?reviews?\b", re.I)
LICENCE_NUMBER_PATTERN = re.compile(
    r"\b(ECRA|ESA|TSSA|WSIB|licen[cs]e|lic\.?|registration|reg\.?)\s*(?:#|no\.?|number)?\s*:?\s*([A-Z]{0,4}[-\s]?\d[\d-]{3,})",
    re.I,
)
COPYRIGHT_YEAR_PATTERN = re.compile(r"(?:©|&copy;|\(c\)|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})", re.I)


@dataclass
class CodeCheckInput:
    desktop: dict[str, Any] = field(default_factory=dict)
    mobile: dict[str, Any] = field(default_factory=dict)
    desktop_metrics: dict[str, Any] = field(default_factory=dict)
    mobile_metrics: dict[str, Any] = field(default_factory=dict)
    requested_url: str | None = None
    final_url: str | None = None
    http_redirects_to_https: bool | None = None
    business_name: str | None = None
    business_phone: str | None = None
    business_address: str | None = None
    google_review_count: int | None = None
    performance_score: float | None = None
    trade: str | None = None
    city: str | None = None
    current_year: int = 2026


INSPECTED = {
    "T1": "Homepage text", "T2": "Homepage text vs listing review count",
    "T5": "Homepage and contact page text", "T6": "Homepage and contact page text",
    "C1": "Mobile homepage, first screen", "C2": "Homepage and linked contact page forms",
    "C3": "First screen, desktop and mobile", "C5": "Mobile homepage while scrolled",
    "C6": "Homepage and linked contact page forms", "K1": "Homepage H1", "K2": "Homepage text",
    "K5": "Homepage and contact page text", "F1": "Homepage footer", "F2": "Not inspected",
    "M1": "Mobile homepage layout", "M3": "Stored PageSpeed result", "M4": "Mobile homepage text",
    "M5": "Mobile homepage buttons and links", "S1": "Final URL and http:// redirect",
    "S2": "Site text and tel links vs listing", "S3": "Homepage structured data",
    "S4": "Homepage title and meta description",
}


def run_code_checks(data: CodeCheckInput) -> dict[str, dict[str, Any]]:
    if not data.desktop and not data.mobile:
        reason = "Website capture did not return page content."
        results = {check_id: unknown(reason) for check_id in CODE_CHECKS}
    else:
        results = {check_id: check(data) for check_id, check in CODE_CHECKS.items()}
    for check_id, row in results.items():
        row.setdefault("inspected", None)
        row["inspected"] = row["inspected"] or INSPECTED.get(check_id)
    return results


# ---------------------------------------------------------------- helpers

def _contact(data: CodeCheckInput) -> dict[str, Any]:
    """The linked contact page, only when it loaded with a success status on the same site."""
    page = data.desktop.get("contact_page") or {}
    return page if page.get("loaded") else {}


def _contact_failure(data: CodeCheckInput) -> str | None:
    page = data.desktop.get("contact_page") or {}
    if page and not page.get("loaded"):
        return f"Contact page {page.get('url')} could not be read ({page.get('reason') or 'not loaded'})."
    return None


def _text(data: CodeCheckInput, *, contact: bool = True) -> str:
    parts = [str(data.desktop.get("text_excerpt") or "")]
    if contact:
        parts.append(str(_contact(data).get("text_excerpt") or ""))
    return " ".join(part for part in parts if part)


def _quote(text: str, match: re.Match[str], width: int = 60) -> str:
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    return "…" + text[start:end].strip() + "…"


def _digits(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else digits


def _trade_terms(trade: str | None) -> tuple[str, ...]:
    normalized = (trade or "").lower().replace("_", " ")
    for key, terms in TRADE_TERMS.items():
        if key in normalized:
            return terms
    words = [word for word in re.findall(r"[a-z]{4,}", normalized) if word not in {"home", "service", "services"}]
    return tuple(words)


def _city(city: str | None) -> str | None:
    value = (city or "").split(",")[0].strip().lower()
    value = re.sub(r"\b(on|ontario|canada|qc|quebec|bc)\b", "", value).strip()
    return value or None


def _contains_any(text: str, terms: tuple[str, ...]) -> str | None:
    lowered = text.lower()
    return next((term for term in terms if term in lowered), None)


def _forms(data: CodeCheckInput) -> list[tuple[str, dict[str, Any]]]:
    home = [("homepage", form) for form in data.desktop.get("forms") or [] if isinstance(form, dict)]
    page = [("contact page", form) for form in _contact(data).get("forms") or [] if isinstance(form, dict)]
    return home + page


def _is_quote_form(form: dict[str, Any]) -> bool:
    """Visible, submittable, 3+ visible fields, asks how to reach the customer, not search/login."""
    return (
        form.get("visible") is True
        and bool(form.get("has_submit"))
        and int(form.get("field_count") or 0) >= 3
        and bool(form.get("has_contact_field"))
        and not form.get("is_search")
        and not form.get("is_login")
    )


def _quote_forms(data: CodeCheckInput) -> list[tuple[str, dict[str, Any]]]:
    return [(where, form) for where, form in _forms(data) if _is_quote_form(form)]


def _hidden_forms(data: CodeCheckInput) -> list[tuple[str, dict[str, Any]]]:
    """Forms present in the page but not visible (popups, collapsed panels)."""
    return [
        (where, form) for where, form in _forms(data)
        if form.get("visible") is not True and int(form.get("hidden_field_count") or form.get("field_count") or 0) >= 2
        and not form.get("is_search") and not form.get("is_login")
    ]


def _frames(data: CodeCheckInput) -> list[str]:
    return [*(data.desktop.get("form_frames") or []), *(_contact(data).get("form_frames") or [])]


# ---------------------------------------------------------------- trust

def check_t1(data: CodeCheckInput) -> dict[str, Any]:
    text = _text(data, contact=False)
    rating = RATING_PATTERN.search(text)
    count = REVIEW_COUNT_PATTERN.search(text)
    if rating and count:
        return check_result("pass", f"Homepage shows {_quote(text, rating, 30)} and {_quote(text, count, 30)}", source="code")
    if rating:
        return check_result(
            "partial", f"Homepage shows a rating without a count: {_quote(text, rating, 30)}",
            source="code", observation="Rating shown, review count missing",
        )
    # Ratings often render inside widgets or images; let the model look at the screenshot.
    return unknown("No rating found in homepage text; may be inside a widget or image.")


def check_t2(data: CodeCheckInput) -> dict[str, Any]:
    if not data.google_review_count:
        return unknown("Google review count not available.")
    text = _text(data, contact=False)
    counts = [
        (int(match.group(1).replace(",", "")), match)
        for match in REVIEW_COUNT_PATTERN.finditer(text)
    ]
    if not counts:
        return unknown("No review count found in homepage text; may be inside a widget.")
    shown, match = max(counts, key=lambda item: item[0])
    google = data.google_review_count
    gap = (google - shown) / google if google else 0
    evidence = f"Site shows {shown} reviews ({_quote(text, match, 25)}); Google has {google}."
    observation = f"{shown:,} on website · {google:,} on Google"
    if gap <= 0.10:
        return check_result("pass", evidence, source="code", observation=observation)
    if gap <= 0.50:
        return check_result("partial", evidence, source="code", observation=observation)
    return check_result("fail", evidence, source="code", observation=observation)


def check_t5(data: CodeCheckInput) -> dict[str, Any]:
    text = _text(data)
    match = LICENCE_NUMBER_PATTERN.search(text)
    if match:
        return check_result("pass", _quote(text, match, 30), source="code")
    licensed = re.search(r"\blicen[cs]ed\b", text, re.I)
    if licensed:
        return check_result(
            "partial", f"Says licensed without a number: {_quote(text, licensed, 40)}",
            source="code", observation="Licensed stated, number missing",
        )
    return unknown("No licence wording in homepage or contact page text.")


def check_t6(data: CodeCheckInput) -> dict[str, Any]:
    text = _text(data)
    match = re.search(r"\binsured\b|\bliability coverage\b", text, re.I)
    if match:
        return check_result("pass", _quote(text, match, 40), source="code")
    # Only two pages are crawled; insurance is often stated on an About page.
    return unknown("Not stated on the homepage or contact page; other pages were not inspected.")


# ---------------------------------------------------------------- conversion

def check_c1(data: CodeCheckInput) -> dict[str, Any]:
    if not data.mobile:
        return unknown("Mobile capture unavailable.")
    links = data.mobile.get("tel_links") or []
    if data.mobile.get("tel_in_first_screen"):
        return check_result("pass", f"Tap-to-call link in the first mobile screen ({links[0] if links else 'tel:'}).", source="code")
    if links:
        return check_result(
            "partial", f"Tap-to-call link exists ({links[0]}) but is below the first mobile screen.",
            source="code", observation="Below the first screen",
        )
    phone = re.search(r"\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}", str(data.mobile.get("text_excerpt") or ""))
    if phone:
        return check_result(
            "partial", f"Phone {phone.group(0)} is shown but not tappable.",
            source="code", observation="Plain-text number",
        )
    return check_result("fail", "No phone number found on the mobile homepage.", source="code", observation="Missing")


def check_c2(data: CodeCheckInput) -> dict[str, Any]:
    if not data.desktop:
        return unknown("Desktop capture unavailable.")
    forms = _quote_forms(data)
    if forms:
        where, form = forms[0]
        hints = ", ".join(form.get("field_hints") or [])[:120]
        return check_result(
            "pass",
            f"Visible form on the {where}: {form.get('field_count')} fields ({hints}) and a submit button.",
            source="code",
        )
    frames = _frames(data)
    if frames:
        return unknown("A possible form or booking widget is embedded; its purpose and fields could not be verified.")
    if _hidden_forms(data):
        where, _ = _hidden_forms(data)[0]
        return unknown(f"A form on the {where} is hidden until opened; its purpose can't be confirmed.")
    failure = _contact_failure(data)
    if failure:
        return unknown(failure)
    contact = _contact(data)
    if contact:
        return check_result(
            "partial", f"Contact page ({contact.get('url')}) loaded but shows no quote form.",
            source="code", observation="Contact page only",
        )
    if int(data.desktop.get("mailto_count") or 0):
        return check_result(
            "partial", "Only an email link on the homepage; no contact page link found.",
            source="code", observation="Email link only",
        )
    return unknown("No visible form and no contact or quote page link found to inspect.")


def check_c3(data: CodeCheckInput) -> dict[str, Any]:
    desktop = data.desktop.get("cta_first_screen") or []
    mobile = data.mobile.get("cta_first_screen") or []
    if desktop and mobile:
        return check_result("pass", f"First-screen buttons: desktop '{desktop[0]}', mobile '{mobile[0]}'.", source="code")
    if desktop or mobile:
        which, label = ("desktop", desktop[0]) if desktop else ("mobile", mobile[0])
        return check_result(
            "partial", f"First-screen button only on {which}: '{label}'.",
            source="code", observation=f"{which.capitalize()} only",
        )
    nav = (data.desktop.get("cta_first_screen_nav") or []) + (data.mobile.get("cta_first_screen_nav") or [])
    if nav:
        return check_result(
            "partial", f"Only a header/nav action in the first screen: '{nav[0]}'.",
            source="code", observation="Navigation only",
        )
    # Image buttons and unusual markup are missed by text matching; let the model check the screenshot.
    return unknown("No action button detected in first-screen text.")


def check_c5(data: CodeCheckInput) -> dict[str, Any]:
    if not data.mobile:
        return unknown("Mobile capture unavailable.")
    pinned = data.mobile.get("pinned_contact") or []
    if pinned:
        return check_result("pass", f"Pinned mobile action: '{pinned[0]}'.", source="code")
    return check_result("fail", "No call or quote button stays pinned on mobile.", source="code", observation="Missing")


def check_c6(data: CodeCheckInput) -> dict[str, Any]:
    forms = _quote_forms(data)
    if forms:
        for where, form in forms:
            if form.get("has_choice") or form.get("has_file"):
                kind = "photo upload" if form.get("has_file") else "service options"
                return check_result("pass", f"Form on the {where} has {kind}.", source="code")
        where, _ = forms[0]
        return check_result(
            "partial", f"Form on the {where} only has free-text fields.",
            source="code", observation="Free text only",
        )
    if _frames(data):
        return unknown("Form is embedded from another service; its fields can't be read.")
    if _hidden_forms(data) or _contact_failure(data) or not _contact(data):
        return unknown("No visible quote form could be inspected.")
    if not _forms(data):
        return check_result("fail", "No form on the homepage or the contact page.", source="code", observation="No form")
    return unknown("Forms found are not quote or contact forms.")


# ---------------------------------------------------------------- content

def check_k1(data: CodeCheckInput) -> dict[str, Any]:
    headings = data.desktop.get("h1_texts") or []
    if not headings:
        return unknown("No H1 on the page; the hero headline may be styled text.")
    heading = headings[0]
    trade = _contains_any(heading, _trade_terms(data.trade))
    city = _city(data.city)
    has_city = bool(city and city in heading.lower())
    if trade and has_city:
        return check_result("pass", f"H1: '{heading[:120]}'", source="code")
    if trade or has_city:
        missing = "city" if trade else "trade"
        return check_result(
            "partial", f"H1 has no {missing}: '{heading[:120]}'",
            source="code", observation=f"{missing.capitalize()} missing",
        )
    return unknown(f"H1 '{heading[:80]}' names neither; the hero headline may be elsewhere.")


def check_k2(data: CodeCheckInput) -> dict[str, Any]:
    text = str(data.desktop.get("text_excerpt") or "")
    if not text:
        return unknown("No homepage text captured.")
    words = int(data.desktop_metrics.get("word_count") or 0) or len(text.split())
    observation = f"{words:,} words"
    evidence = f"Homepage has about {observation}."
    if 300 <= words <= 2500:
        return check_result("pass", evidence, source="code", observation=observation)
    if 150 <= words < 300 or 2500 < words <= 4000:
        return check_result("partial", evidence, source="code", observation=observation)
    return check_result("fail", evidence, source="code", observation=observation)


def check_k5(data: CodeCheckInput) -> dict[str, Any]:
    text = _text(data)
    for pattern in PLACEHOLDER_PATTERNS:
        match = re.search(pattern, text, re.I)
        if match:
            return check_result(
                "fail", f"Placeholder text: {_quote(text, match, 30)}",
                source="code", observation=f"Placeholder text: {match.group(0)}",
            )
    return unknown("No placeholder text found; typos need a read-through.")


# ---------------------------------------------------------------- freshness

def check_f1(data: CodeCheckInput) -> dict[str, Any]:
    footer = str(data.desktop.get("footer_text") or "")
    if not data.desktop:
        return unknown("Desktop capture unavailable.")
    years = [int(year) for year in COPYRIGHT_YEAR_PATTERN.findall(footer)]
    if not years:
        return check_result("pass", "No copyright year shown in the footer.", source="code")
    year = max(years)
    evidence = f"Footer shows © {year} (copyright year only; not proof of the last redesign)."
    if year >= data.current_year - 1:
        return check_result("pass", evidence, source="code", observation=f"© {year}")
    return check_result("fail", evidence, source="code", observation=f"© {year}")


def check_f2(_data: CodeCheckInput) -> dict[str, Any]:
    return unknown("Link check not run (only counted when confirmed by a direct fetch).")


# ---------------------------------------------------------------- mobile

def check_m1(data: CodeCheckInput) -> dict[str, Any]:
    overflow = data.mobile_metrics.get("horizontal_overflow_px")
    if not isinstance(overflow, (int, float)):
        return unknown("Mobile layout metrics unavailable.")
    observation = f"{int(overflow)} px sideways overflow"
    evidence = f"{observation} at phone width."
    if overflow <= 0:
        return check_result("pass", evidence, source="code", observation=observation)
    return check_result("partial" if overflow <= 20 else "fail", evidence, source="code", observation=observation)


def check_m3(data: CodeCheckInput) -> dict[str, Any]:
    score = data.performance_score
    if score is None:
        return unknown("PageSpeed score not available.")
    evidence = f"PageSpeed performance {round(score)}."
    if score >= 70:
        return check_result("pass", evidence, source="code", observation=f"{round(score)}/100")
    return check_result("partial" if score >= 50 else "fail", evidence, source="code", observation=f"{round(score)}/100")


def check_m4(data: CodeCheckInput) -> dict[str, Any]:
    size = data.mobile.get("body_font_px")
    if not isinstance(size, (int, float)) or size <= 0:
        return unknown("Mobile text size unavailable.")
    evidence = f"Body text is {size:g}px on mobile."
    if size >= 16:
        return check_result("pass", evidence, source="code", observation=f"{size:g} px")
    return check_result("partial" if size >= 14 else "fail", evidence, source="code", observation=f"{size:g} px")


def check_m5(data: CodeCheckInput) -> dict[str, Any]:
    ratio = data.mobile_metrics.get("small_tap_target_ratio")
    if not isinstance(ratio, (int, float)):
        return unknown("Mobile tap-target metrics unavailable.")
    observation = f"{round(ratio * 100)}% under 44 px"
    evidence = f"{round(ratio * 100)}% of mobile buttons/links are under 44px."
    if ratio <= 0.10:
        return check_result("pass", evidence, source="code", observation=observation)
    return check_result("partial" if ratio <= 0.25 else "fail", evidence, source="code", observation=observation)


# ---------------------------------------------------------------- technical

def check_s1(data: CodeCheckInput) -> dict[str, Any]:
    final = (data.final_url or "").lower()
    if not final:
        return unknown("Final URL unavailable.")
    if not final.startswith("https://"):
        return check_result("fail", f"Site loads over plain HTTP ({data.final_url}).", source="code", observation="HTTP only")
    requested = (data.requested_url or "").lower()
    if requested.startswith("http://") or data.http_redirects_to_https:
        return check_result("pass", "HTTPS works and http:// redirects to it.", source="code")
    if data.http_redirects_to_https is False:
        return check_result("partial", "HTTPS works, but http:// does not redirect to it.", source="code", observation="No HTTP redirect")
    return unknown("HTTPS works; the http:// redirect could not be checked.")


def check_s2(data: CodeCheckInput) -> dict[str, Any]:
    phone = _digits(data.business_phone)
    if len(phone) < 10:
        return unknown("Listing phone number not available.")
    text = _text(data)
    tel_digits = {_digits(link) for link in [*(data.desktop.get("tel_links") or []), *(data.mobile.get("tel_links") or [])]}
    page_digits = {_digits(match) for match in re.findall(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", text)}
    if not tel_digits and not page_digits:
        return unknown("No phone number found on the site.")
    if phone not in tel_digits | page_digits:
        shown = next(iter(tel_digits or page_digits))
        return check_result(
            "fail", f"Site phone {shown} differs from the listing phone {phone}.",
            source="code", observation="Phone number differs",
        )
    name = (data.business_name or "").lower()
    name_core = re.sub(r"\b(inc|ltd|llc|corp|co|limited|the)\b\.?", "", name).strip(" .,&")
    name_ok = bool(name_core) and name_core in text.lower()
    street = re.match(r"\s*(\d+[a-z]?)\s+([a-z]+)", (data.business_address or "").lower())
    address_ok = bool(street) and bool(re.search(rf"\b{street.group(1)}\s+{street.group(2)}", text.lower())) if street else False
    if name_ok and address_ok:
        return check_result("pass", "Name, street address and phone on the site match the listing.", source="code")
    missing = ", ".join(part for part, ok in (("name", name_ok), ("address", address_ok)) if not ok)
    return check_result(
        "partial", f"Phone matches the listing; {missing} not found matching on the site.",
        source="code", observation=f"Phone matches · {missing} unconfirmed",
    )


def check_s3(data: CodeCheckInput) -> dict[str, Any]:
    if not data.desktop:
        return unknown("Desktop capture unavailable.")
    types = [str(value) for value in data.desktop.get("schema_types") or []]
    local = [value for value in types if value.lower() in LOCAL_BUSINESS_SCHEMA_TYPES
             or value.lower().endswith(("business", "contractor"))]
    if local:
        return check_result("pass", f"Schema type: {local[0]}.", source="code")
    if any(value.lower() == "organization" for value in types):
        return check_result("partial", "Only generic Organization schema.", source="code", observation="Organization only")
    return check_result("fail", "No LocalBusiness schema found.", source="code", observation="Missing")


def check_s4(data: CodeCheckInput) -> dict[str, Any]:
    if not data.desktop:
        return unknown("Desktop capture unavailable.")
    title = str(data.desktop.get("title") or "")
    meta = str(data.desktop.get("meta_description") or "")
    city = _city(data.city)
    title_ok = bool(_contains_any(title, _trade_terms(data.trade))) and bool(city and city in title.lower())
    evidence = f"Title: '{title[:90] or 'none'}'; meta description {'present' if meta else 'missing'}."
    if title_ok and meta:
        return check_result("pass", evidence, source="code")
    title_finding = "Title includes trade and city" if title_ok else "Title lacks trade or city"
    observation = f"{title_finding} · Meta description {'present' if meta else 'missing'}"
    if title_ok or meta:
        return check_result("partial", evidence, source="code", observation=observation)
    return check_result("fail", evidence, source="code", observation=observation)


CODE_CHECKS = {
    "T1": check_t1, "T2": check_t2, "T5": check_t5, "T6": check_t6,
    "C1": check_c1, "C2": check_c2, "C3": check_c3, "C5": check_c5, "C6": check_c6,
    "K1": check_k1, "K2": check_k2, "K5": check_k5,
    "F1": check_f1, "F2": check_f2,
    "M1": check_m1, "M3": check_m3, "M4": check_m4, "M5": check_m5,
    "S1": check_s1, "S2": check_s2, "S3": check_s3, "S4": check_s4,
}


def stock_image_hints(data: CodeCheckInput) -> list[str]:
    """Image URLs from known stock sites, passed to the model as a hint for T8."""
    urls = [str(url) for url in data.desktop.get("image_urls") or []]
    return [url[:160] for url in urls if any(host in url.lower() for host in STOCK_IMAGE_HOSTS)][:5]
