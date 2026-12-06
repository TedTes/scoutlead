from signal_collection.service import _normalized_pagespeed_payload


def _pagespeed_payload(categories: dict[str, float]) -> dict:
    return {
        "lighthouseResult": {
            "categories": {
                key: {"score": value / 100} for key, value in categories.items()
            },
            "audits": {},
        }
    }


def test_website_quality_grade_requires_all_lighthouse_categories() -> None:
    partial = _normalized_pagespeed_payload(
        _pagespeed_payload(
            {
                "performance": 40,
                "accessibility": 80,
                "best-practices": 70,
            }
        )
    )
    complete = _normalized_pagespeed_payload(
        _pagespeed_payload(
            {
                "performance": 40,
                "accessibility": 80,
                "best-practices": 70,
                "seo": 90,
            }
        )
    )

    assert partial is not None
    assert partial["website_quality_score"] is None
    assert complete is not None
    assert complete["website_quality_score"] == 70
