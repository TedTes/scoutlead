"""Whether a business's listed website is one branch's page on a larger company's site.

Map listings for a branch of a larger company link to that company's page for the branch
("brokerlink.ca/locations/ontario/toronto", "cooperators.ca/local/rjb-insurance-group",
"belairdirect.com/en/contact-us/toronto-office.html"), not to a site of the business's own.

The address alone is only a hint: an independent firm can have a "/locations/our-office" page. A
business counts as a branch only when its address points at one branch's page AND another business
at a different address in the index lists the same site (both addresses known). Once a second branch
turns up, the first is marked too, so which one was found first doesn't matter. Excluding an
independent business by mistake costs more than missing a chain, so anything less certain is "not a
branch". A large company that lists its homepage, or whose other branches aren't indexed yet, is not
caught.
"""

from __future__ import annotations

from urllib.parse import urlsplit

# A path part naming a company's list of places; the part after it names one of them.
BRANCH_LISTS = frozenset({
    "locations", "our-locations", "office-locations", "local", "branches", "stores", "store-locator",
    "find-a-branch", "find-an-office",
})
# A path part that itself names one branch office ("toronto-office", "downtown-branch").
BRANCH_SUFFIXES = ("-office", "-branch")


def _split(url: str | None):
    text = (url or "").strip()
    if not text:
        return None
    try:
        return urlsplit(text if "://" in text else f"https://{text}")
    except ValueError:  # A malformed stored address ("https://[old-listing.example") can't be read.
        return None


def branch_path(url: str | None) -> bool | None:
    """True when the address points at one branch's page; None when there is no readable address."""
    parts = _split(url)
    if parts is None or not parts.hostname:
        return None
    segments = [segment.casefold().removesuffix(".html").removesuffix(".htm")
                for segment in parts.path.split("/") if segment]
    return any(
        (segment in BRANCH_LISTS and index + 1 < len(segments)) or segment.endswith(BRANCH_SUFFIXES)
        for index, segment in enumerate(segments)
    )


def site_domain(url: str | None) -> str | None:
    parts = _split(url)
    host = (parts.hostname or "") if parts else ""
    return host.removeprefix("www.") or None


def other_place(address: str | None, other: str | None) -> bool:
    """Both addresses are known and name different places; a missing address proves nothing."""
    first, second = (" ".join((value or "").casefold().split()) for value in (address, other))
    return bool(first and second and first != second)


def website_is_branch_page(url: str | None, *, site_shared_elsewhere: bool) -> bool | None:
    """A branch's page on a larger company's site, confirmed by another business there; None without a site."""
    path = branch_path(url)
    if path is None:
        return None
    return path and site_shared_elsewhere


def classify_site(listings: list[tuple[str, str | None, str | None]]) -> dict[str, bool | None]:
    """Every business listing one site, as (id, website, address): which are branch pages.

    Judged over the whole site at once, so the answer doesn't depend on which listing was found first;
    a listing of the company's homepage at another address confirms a branch page as much as another
    branch page does.
    """
    available = [(business_id, address) for business_id, url, address in listings if site_domain(url)]
    return {
        business_id: website_is_branch_page(url, site_shared_elsewhere=any(
            other_id != business_id and other_place(address, other_address)
            for other_id, other_address in available
        ))
        for business_id, url, address in listings
    }
