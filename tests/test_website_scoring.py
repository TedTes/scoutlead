from __future__ import annotations

import pytest

from leads.assessment import assess_lead
from website_scoring.code_checks import CodeCheckInput, run_code_checks, stock_image_hints
from website_scoring.merge import ModelCheck, checks_for_model, merge_results
from website_scoring.rubric import CATEGORIES, CHECKS
from website_scoring.scorecard import (
    apply_override,
    build_scorecard,
    check_result,
    unknown,
)


def _all(value: str) -> dict:
    return {check.id: check_result(value, "evidence", source="code") for check in CHECKS}


def test_rubric_totals_one_hundred_points() -> None:
    assert sum(category.weight for category in CATEGORIES) == 100
    assert sum(check.points for check in CHECKS) == 100
    assert len({check.id for check in CHECKS}) == len(CHECKS)


def test_scorecard_counts_pass_partial_fail_and_leaves_unknown_out() -> None:
    results = _all("pass")
    results["C2"] = check_result("fail", "No form found.", source="code")  # -6
    results["F1"] = check_result("fail", "Footer shows © 2023.", source="code")  # -1 (weak signal)
    results["C1"] = check_result("partial", "Phone not tappable.", source="code")  # -2.5
    results["M3"] = unknown("PageSpeed score not available.")  # left out
    summary = build_scorecard(results)["summary"]

    assert summary["coverage"] == 96
    assert summary["site_score"] == round((96 - 9.5) / 96 * 100)
    assert summary["opportunity"] == 100 - summary["site_score"]
    assert [fact["id"] for fact in summary["email_facts"]] == ["C2", "C1", "F1"]
    assert "shortlist_signal" not in summary
    assert summary["unknown_count"] == 1


def test_category_with_less_than_half_known_is_not_scored() -> None:
    results = _all("pass")
    for check_id in ("M1", "M2", "M3"):  # 11 of 15 mobile points unknown
        results[check_id] = unknown("Mobile capture unavailable.")
    summary = build_scorecard(results)["summary"]
    mobile = next(row for row in summary["categories"] if row["key"] == "mobile")
    assert mobile["enough_data"] is False
    assert mobile["percent"] is None
    assert summary["site_score"] == 100


def test_known_value_without_evidence_becomes_unknown() -> None:
    row = check_result("fail", "", source="llm")
    assert row["value"] == "unknown"
    assert row["reason"] == "No evidence given."


def test_override_recomputes_summary_and_can_be_cleared() -> None:
    results = _all("pass")
    results["T8"] = check_result("fail", "Only stock photos.", source="llm")
    scorecard = build_scorecard(results)
    assert scorecard["summary"]["site_score"] == 96

    corrected = apply_override(scorecard, "T8", value="pass", evidence="Photos are their own jobs.", actor="u1", at="now")
    assert corrected["summary"]["site_score"] == 100
    row = next(row for row in corrected["checks"] if row["id"] == "T8")
    assert row["value"] == "fail" and row["override"]["value"] == "pass"

    cleared = apply_override(corrected, "T8", value=None, evidence=None, actor="u1", at="later")
    assert cleared["summary"]["site_score"] == 96
    assert "override" not in next(row for row in cleared["checks"] if row["id"] == "T8")


def test_correction_uses_its_own_evidence_and_keeps_the_original() -> None:
    results = _all("pass")
    results["T8"] = check_result("pass", "Six original project photos.", source="llm", inspected="homepage text")
    corrected = apply_override(
        build_scorecard(results), "T8", value="fail", evidence="All six are iStock images.", actor="u1", at="now",
    )
    row = next(row for row in corrected["checks"] if row["id"] == "T8")
    assert row["evidence"] == "Six original project photos."  # original kept for reference
    fact = next(fact for fact in corrected["summary"]["email_facts"] if fact["id"] == "T8")
    assert fact["evidence"] == "All six are iStock images."


@pytest.mark.parametrize(
    ("check_value", "verdict", "website_score"),
    [("pass", "not_qualified", 0), ("fail", "qualified", 100), ("unknown", "insufficient_evidence", None)],
)
def test_lead_evaluation_uses_the_website_score_and_coverage(check_value, verdict, website_score):
    evidence = {"google_review_count": {"value": 24}}
    result, _reason, assessment = assess_lead(
        evidence, build_scorecard(_all(check_value)), has_recorded_url=True, website_url="https://example.test",
    )
    assert result == verdict
    assert assessment["website_score"] == website_score


def _roofer_page() -> CodeCheckInput:
    text = (
        "Toronto Roof Repairs. Roof repair in Mississauga and Toronto. 4.9 stars from 10 reviews. "
        "Fully licensed and insured. ECRA licence # 7012345. Call (416) 247-2769. "
        "2175 Dunwin Dr Unit 6, Mississauga. " + "Roofing work done right. " * 80
    )
    return CodeCheckInput(
        desktop={
            "text_excerpt": text,
            "footer_text": "© 2024 Toronto Roof Repairs. All rights reserved.",
            "h1_texts": ["Roof repair in Mississauga"],
            "title": "Roof Repair Mississauga | Toronto Roof Repairs",
            "meta_description": "",
            "tel_links": ["tel:4162472769"],
            "cta_first_screen": ["Get a free quote"],
            "forms": [{"field_count": 4, "has_submit": True, "has_choice": False, "has_file": False,
                       "has_textarea": True, "has_contact_field": True, "visible": True,
                       "field_hints": ["text name", "email email", "tel phone", "message"]}],
            "schema_types": ["Organization"],
            "image_urls": ["https://media.istockphoto.com/roof.jpg", "https://site.ca/our-crew.jpg"],
        },
        mobile={"tel_links": ["tel:4162472769"], "tel_in_first_screen": True, "cta_first_screen": [],
                "pinned_contact": [], "body_font_px": 15, "text_excerpt": text},
        desktop_metrics={"word_count": 520},
        mobile_metrics={"horizontal_overflow_px": 0, "small_tap_target_ratio": 0.3},
        requested_url="https://torontoroofrepairs.ca",
        final_url="https://torontoroofrepairs.ca/",
        http_redirects_to_https=True,
        business_name="Toronto Roof Repairs Inc",
        business_phone="+1 416-247-2769",
        business_address="2175 Dunwin Dr Unit 6, Mississauga, ON",
        google_review_count=154,
        performance_score=None,
        trade="home_service_roofing",
        city="Mississauga",
        current_year=2026,
    )


def test_code_checks_read_captured_facts_with_evidence() -> None:
    results = run_code_checks(_roofer_page())
    values = {key: row["value"] for key, row in results.items()}
    assert values["T1"] == "pass"
    assert values["T2"] == "fail" and "154" in results["T2"]["evidence"]
    assert results["T2"]["observation"] == "10 on website · 154 on Google"
    assert values["T5"] == "pass" and values["T6"] == "pass"
    assert values["C1"] == "pass"
    assert values["C2"] == "pass"
    assert values["C3"] == "partial"  # desktop only
    assert values["C5"] == "fail"
    assert values["C6"] == "partial"
    assert values["K1"] == "pass"
    assert values["K2"] == "pass"
    assert results["K2"]["observation"] == "520 words"
    assert values["F1"] == "fail" and "2024" in results["F1"]["evidence"]
    assert results["C2"]["inspected"] == "Homepage and linked contact page forms"
    assert values["F2"] == "unknown"
    assert values["M1"] == "pass" and values["M3"] == "unknown"
    assert values["M4"] == "partial" and values["M5"] == "fail"
    assert values["S1"] == "pass" and values["S2"] == "pass"
    assert values["S3"] == "partial" and values["S4"] == "partial"
    assert all(row["evidence"] for row in results.values() if row["value"] != "unknown")
    assert stock_image_hints(_roofer_page()) == ["https://media.istockphoto.com/roof.jpg"]


def test_missing_capture_makes_every_code_check_unknown() -> None:
    results = run_code_checks(CodeCheckInput())
    assert {row["value"] for row in results.values()} == {"unknown"}


def test_model_only_fills_checks_it_was_asked_for() -> None:
    code = run_code_checks(_roofer_page())
    specs = checks_for_model(code)
    requested = {spec["id"] for spec in specs}
    assert "T8" in requested and "M2" in requested
    assert "C2" not in requested  # code-owned
    assert "T1" not in requested  # code_llm already answered by code
    merged = merge_results(
        code,
        [
            ModelCheck(id="T8", value="fail", observation="0 project photos",
                       evidence="Hero photo is an iStock image."),
            ModelCheck(id="C2", value="fail", evidence="Model must not override code."),
            ModelCheck(id="T3", value="pass", observation="Same business", evidence=""),
        ],
        requested_ids=requested,
        model_available=True,
    )
    assert merged["T8"]["value"] == "fail" and merged["T8"]["source"] == "llm"
    assert merged["C2"]["value"] == "pass" and merged["C2"]["source"] == "code"
    assert merged["T3"]["value"] == "unknown"  # no evidence
    assert merged["T4"]["value"] == "unknown"  # not answered
    rows = {row["id"]: row for row in build_scorecard(merged)["checks"]}
    assert rows["T8"]["observation"] == "0 project photos"
    assert rows["T3"]["observation"] is None


def _page_with_forms(home_forms: list, contact_page: dict | None = None) -> CodeCheckInput:
    page = _roofer_page()
    page.desktop = {**page.desktop, "forms": home_forms, "form_frames": [], "mailto_count": 0}
    if contact_page is not None:
        page.desktop["contact_page"] = contact_page
    return page


QUOTE_FORM = {"field_count": 4, "has_submit": True, "has_contact_field": True, "visible": True,
              "has_choice": True, "field_hints": ["text name", "tel phone", "select service"]}


def test_hidden_form_is_unknown_not_a_pass() -> None:
    hidden = {**QUOTE_FORM, "visible": False, "field_count": 0, "hidden_field_count": 4}
    results = run_code_checks(_page_with_forms([hidden]))
    assert results["C2"]["value"] == "unknown" and "hidden" in results["C2"]["reason"]
    assert results["C6"]["value"] == "unknown"


def test_form_on_a_404_contact_page_does_not_count() -> None:
    failed = {"url": "https://roofer.test/contact", "loaded": False, "status_code": 404, "reason": "HTTP 404"}
    results = run_code_checks(_page_with_forms([], failed))
    assert results["C2"]["value"] == "unknown" and "404" in results["C2"]["reason"]


def test_iframe_url_alone_does_not_verify_a_quote_form() -> None:
    page = _page_with_forms([])
    page.desktop["form_frames"] = ["https://example.typeform.com/to/test"]
    results = run_code_checks(page)
    assert results["C2"]["value"] == "unknown"
    assert results["C6"]["value"] == "unknown"


def test_search_and_newsletter_forms_are_not_quote_forms() -> None:
    search = {**QUOTE_FORM, "is_search": True}
    newsletter = {**QUOTE_FORM, "field_count": 1}
    loaded = {"url": "https://roofer.test/contact", "loaded": True, "status_code": 200, "forms": [newsletter]}
    results = run_code_checks(_page_with_forms([search], loaded))
    assert results["C2"]["value"] == "partial" and "no quote form" in results["C2"]["evidence"]


def test_visible_quote_form_on_a_loaded_contact_page_passes() -> None:
    loaded = {"url": "https://roofer.test/contact", "loaded": True, "status_code": 200, "forms": [QUOTE_FORM]}
    results = run_code_checks(_page_with_forms([], loaded))
    assert results["C2"]["value"] == "pass" and "contact page" in results["C2"]["evidence"]
    assert results["C6"]["value"] == "pass"


def test_insurance_not_found_is_unknown_because_only_two_pages_are_crawled() -> None:
    page = _roofer_page()
    page.desktop = {**page.desktop, "text_excerpt": "Roof repair in Mississauga. Call (416) 247-2769."}
    assert run_code_checks(page)["T6"]["value"] == "unknown"
