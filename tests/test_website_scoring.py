from __future__ import annotations

import pytest

from leads.assessment import assess_lead
from leads.opportunity import OPPORTUNITY_FINDING_ORDER, OPPORTUNITY_SORT_VERSION, make_opportunity_key
from website_scoring.code_checks import CodeCheckInput, run_code_checks, stock_image_hints
from website_scoring.merge import ModelCheck, checks_for_model, merge_results
from website_scoring.rubric import CATEGORIES, CHECKS
from website_scoring.findings import (
    apply_override,
    build_checks,
    check_result,
    unknown,
    website_issues,
)


def _all(value: str) -> dict:
    return {check.id: check_result(value, "evidence", source="code") for check in CHECKS}


def test_opportunity_key_ranks_only_documented_opportunities() -> None:
    url = "https://example.test"
    review = {
        "website_url": url,
        "website_checks": build_checks({
            "C2": check_result("partial", "Contact page loads and has no form.", source="code"),
            "C1": check_result("fail", "", source="llm"),
            "S1": check_result("partial", "HTTPS works but HTTP does not redirect.", source="code"),
            "S2": check_result("partial", "Phone matches and address is unconfirmed.", source="code"),
            "F1": check_result("fail", "Footer shows 2018.", source="code"),
        }),
    }
    key = make_opportunity_key(review, stored_url=url)
    assert key == "1" + "0" * (len(OPPORTUNITY_FINDING_ORDER) - 1)

    review["website_checks"] = apply_override(
        review["website_checks"], "C1", value="partial", evidence="Phone number is plain text.",
        actor="reviewer", at="now",
    )
    corrected = make_opportunity_key(review, stored_url=url)
    assert corrected.startswith("11")
    assert corrected > key


def test_opportunity_migration_backfills_and_reuses_saved_evidence(monkeypatch) -> None:
    from datetime import datetime, timezone
    from importlib import import_module

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = import_module("db.migrations.versions.20261211_0112_opportunity_keys")
    before = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    url = "https://example.test"
    review = {
        "website_url": url,
        "website_checks": build_checks({"C2": check_result("fail", "No form found.", source="code")}),
    }
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        legacy = sa.Table(
            "lead_evaluations", sa.MetaData(),
            sa.Column("workspace_id", sa.String, primary_key=True),
            sa.Column("business_id", sa.String, primary_key=True),
            sa.Column("website_url", sa.Text),
            sa.Column("review", sa.JSON),
            sa.Column("updated_at", sa.DateTime(timezone=True)),
        )
        legacy.create(connection)
        connection.execute(legacy.insert().values(
            workspace_id="workspace", business_id="business", website_url=url, review=review, updated_at=before,
        ))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        table = sa.Table("lead_evaluations", sa.MetaData(), autoload_with=connection)
        original = connection.execute(sa.select(table)).mappings().one()
        assert original.opportunity_sort_version == OPPORTUNITY_SORT_VERSION
        assert original.opportunity_key == make_opportunity_key(review, stored_url=url)
        assert original.updated_at.replace(tzinfo=timezone.utc) == before
        connection.execute(table.update().values(opportunity_key="0", opportunity_sort_version=0))
        migration._backfill(connection)
        assert connection.execute(sa.select(table)).mappings().one() == original


def test_rubric_has_unique_checks_with_known_categories() -> None:
    assert len({check.id for check in CHECKS}) == len(CHECKS)
    assert {check.category for check in CHECKS} == {category.key for category in CATEGORIES}


def test_website_findings_show_only_evidenced_issues() -> None:
    results = _all("pass")
    results["C2"] = check_result("fail", "No form found.", source="code")
    results["C1"] = check_result("partial", "Phone not tappable.", source="code", observation="Desktop only")
    results["M4"] = unknown("Mobile capture unavailable.")
    checks = build_checks(results)

    assert [(item["id"], item["observation"]) for item in website_issues(checks)] == [
        ("C1", "Desktop only"), ("C2", "No form found."),
    ]
    assert "summary" not in checks
    assert all("points" not in row for row in checks["checks"])
    assert all("points" not in item for item in checks_for_model(results))


def test_known_value_without_evidence_becomes_unknown() -> None:
    row = check_result("fail", "", source="llm")
    assert row["value"] == "unknown"
    assert row["reason"] == "No evidence given."


def test_override_updates_findings_and_can_be_cleared() -> None:
    results = _all("pass")
    results["T8"] = check_result("fail", "Only stock photos.", source="llm")
    checks = build_checks(results)
    assert [item["id"] for item in website_issues(checks)] == ["T8"]

    corrected = apply_override(checks, "T8", value="pass", evidence="Photos are their own jobs.", actor="u1", at="now")
    assert website_issues(corrected) == []
    row = next(row for row in corrected["checks"] if row["id"] == "T8")
    assert row["value"] == "fail" and row["override"]["value"] == "pass"

    cleared = apply_override(corrected, "T8", value=None, evidence=None, actor="u1", at="later")
    assert website_issues(cleared) == website_issues(checks)
    assert "override" not in next(row for row in cleared["checks"] if row["id"] == "T8")


def test_correction_uses_its_own_evidence_and_keeps_the_original() -> None:
    results = _all("pass")
    results["T8"] = check_result("pass", "Six original project photos.", source="llm", inspected="homepage text")
    corrected = apply_override(
        build_checks(results), "T8", value="fail", evidence="All six are iStock images.", actor="u1", at="now",
    )
    row = next(row for row in corrected["checks"] if row["id"] == "T8")
    assert row["evidence"] == "Six original project photos."  # original kept for reference
    assert website_issues(corrected)[0]["observation"] == "All six are iStock images."


@pytest.mark.parametrize(
    ("results", "verdict", "website_state"),
    [
        (_all("pass"), "not_qualified", "no_findings"),
        ({**_all("pass"), "C1": check_result("partial", "Phone number is plain text.", source="code")},
         "qualified", "findings"),
        ({"C1": check_result("partial", "Phone number is plain text.", source="code")}, "qualified", "findings"),
        ({"C1": check_result("fail", "", source="llm")}, "insufficient_evidence", "unchecked"),
    ],
)
def test_lead_evaluation_uses_actual_findings(results, verdict, website_state):
    evidence = {"google_review_count": {"value": 24}}
    result, _reason, assessment = assess_lead(
        evidence, build_checks(results), has_recorded_url=True, website_url="https://example.test",
    )
    assert result == verdict
    assert assessment["website_state"] == website_state
    assert assessment["review_count"] == 24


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
    assert values["M1"] == "pass"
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
    rows = {row["id"]: row for row in build_checks(merged)["checks"]}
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


def test_migration_reuses_legacy_findings_and_keeps_source_expiry(monkeypatch) -> None:
    from datetime import datetime, timedelta, timezone
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, select

    from db.models import LeadEvaluationModel
    from leads.assessment import POLICY_VERSION

    migration = import_module("db.migrations.versions.20261210_0111_website_findings")
    now = datetime.now(timezone.utc)
    review_expiry = now + timedelta(days=2)
    checks = build_checks({
        **_all("pass"),
        "C1": check_result("partial", "Phone number is plain text.", source="code"),
    })
    checks["summary"] = {"opportunity": 30}
    for row in checks["checks"]:
        row["points"] = 4
    legacy_review = {
        "verdict": "not_qualified",
        "policy_version": migration.OLD_POLICY,
        "website_url": "https://example.test",
        "scorecard": checks,
        "evidence": [
            {"key": "google_review_count", "value": 24, "provider": "google_places",
             "expires_at": review_expiry.isoformat()},
            {"key": "website_quality_score", "value": 70},
        ],
        "assessment": {"website_score": 30},
    }
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        table = LeadEvaluationModel.__table__
        table.create(connection)
        connection.execute(table.insert(), {
            "workspace_id": "workspace", "business_id": "business", "job_id": "original-job",
            "website_url": legacy_review["website_url"], "verdict": legacy_review["verdict"],
            "rubric_version": migration.OLD_POLICY, "expires_at": now + timedelta(days=30),
            "review": legacy_review, "created_at": now, "updated_at": now,
        })
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        saved = connection.execute(select(table)).mappings().one()

        assert saved.verdict == "qualified"
        assert saved.rubric_version == POLICY_VERSION
        assert saved.job_id == "original-job"
        assert saved.expires_at.replace(tzinfo=timezone.utc) == review_expiry
        assert saved.updated_at > now.replace(tzinfo=None)
        assert saved.review["findings"] == [
            {"id": "C1", "label": "Tap-to-call on mobile", "observation": "Phone number is plain text."},
        ]
        assert "scorecard" not in saved.review
        assert "website_score" not in saved.review["assessment"]
        assert "summary" not in saved.review["website_checks"]
        assert all("points" not in check for check in saved.review["website_checks"]["checks"])
        assert [item["key"] for item in saved.review["evidence"]] == ["google_review_count"]
