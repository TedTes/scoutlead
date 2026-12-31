from leads.provenance import discovery_source_label, evidence_source_label


def test_found_in_is_the_source_that_discovered_the_business_not_a_later_check():
    raw = [{"source": "domain_rdap"}, {"source": "openstreetmap"}, {"source": "company_website_signal"}]
    assert discovery_source_label(raw) == "OpenStreetMap"
    assert discovery_source_label([{"source": "domain_rdap"}, {"source": "company_website_signal"}]) is None


def test_public_web_search_is_a_discovery_source_only_with_business_proof():
    web_check = {"source": "configured_search", "raw": {"source_url": "https://example.com/"}}
    web_discovery = {
        "source": "configured_search",
        "raw": {"match_origin": "business_index", "business_proof": "site_contact"},
    }
    assert discovery_source_label([web_check, {"source": "openstreetmap"}]) == "OpenStreetMap"
    assert discovery_source_label([web_check]) is None
    assert discovery_source_label([web_discovery]) == "Public web search"


def test_each_finding_names_what_it_was_read_from():
    assert evidence_source_label("public_list", key="public_list.photographers",
                                 label="Listed in Professional Photographers Directory") \
        == "Professional Photographers Directory"
    assert evidence_source_label("website") == "Website"
    assert evidence_source_label("domain_rdap") == "Domain registration"
    assert evidence_source_label("toronto_business_licences") == "Toronto business licences"
    assert evidence_source_label("something_new") is None
