"""Pilot: find the online presence of businesses known only from a Toronto licence.

Two steps, so nothing reaches the database without a person checking it:

1. Preview (searches, writes nothing to the database). One JSON line per business: its licence, the
   outcome (confirmed, only_unverified, nothing_found, search_failed), the searches and pages it cost,
   and each page found with the text that tied it to the business. Then a summary of the automatic labels.
   It checks up to eight results from each of up to two searches per business.
   It stops at the search budget, or as soon as the search provider refuses (bad key, no quota).

       python -m business_index.online_presence_pilot preview --limit 100 --out pilot.jsonl

2. Apply (no searches). A reviewer edits the preview file: sets "reviewed": true on each business they
   checked and "approved": true on each page that is really that business. Apply stores only those:

   - an "online_presence" fact listing the approved pages (reviewed with none approved: searched, none found)
   - the approved own website on the business, when it has none

   A business whose licence record changed since the preview is skipped.

       python -m business_index.online_presence_pilot apply pilot.jsonl     (or "-" to read stdin)
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
import sys
from typing import IO, Iterable

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue
from business_index.online_presence import (
    FACT_KEY, SOURCE, Identity, PresenceFinder, PresenceResult, SearchUnavailable, presence_judge_from_ai,
)
from business_index.toronto_licences import ATTRIBUTE, licence_in_force
from db.models import BusinessAttributeModel, BusinessModel
from shared.utils import utcnow

FACT_DAYS = 90
DEFAULT_SEARCH_BUDGET = 250


def _phone_key(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", value or "")[-10:]
    return digits if len(digits) == 10 else None


def pilot_identities(session: Session, limit: int) -> list[tuple[Identity, dict]]:
    """Licence businesses with no website and no earlier check, taken across categories in turn.
    Returns (identity, licence facts kept with the preview: number, category, record hash)."""
    checked = exists(select(BusinessAttributeModel.id).where(
        BusinessAttributeModel.business_id == BusinessModel.id, BusinessAttributeModel.attribute_key == FACT_KEY,
    )).correlate(BusinessModel)
    rows = session.execute(
        select(BusinessModel.id, BusinessAttributeModel.evidence, BusinessAttributeModel.evidence_hash,
               BusinessAttributeModel.source_external_id)
        .join(BusinessAttributeModel, BusinessAttributeModel.business_id == BusinessModel.id)
        .where(BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessModel.status == "active",
               BusinessModel.website_url.is_(None), ~checked)
        .order_by(BusinessAttributeModel.source_external_id)
    ).all()
    phone_counts = _businesses_per_phone(session)
    by_category: dict[str, list] = defaultdict(list)
    for business_id, evidence, evidence_hash, licence_number in rows:
        evidence = evidence or {}
        if not licence_in_force(evidence):
            continue
        address = str(evidence.get("address") or "")
        street = address.split(",", 1)[0] if "," in address else None
        match = re.search(r"([A-Z]\d[A-Z])\s?(\d[A-Z]\d)", address, re.I)
        postal = " ".join(match.groups()).upper() if match else None
        phone = evidence.get("phone")
        identity = Identity(business_id, str(evidence.get("company_name") or ""), street, postal, phone,
                            shared_phone=phone_counts.get(_phone_key(phone) or "", 0) > 1)
        category = str(evidence.get("licence_category") or "")
        if identity.name:
            by_category[category].append((identity, {
                "licence_number": licence_number, "category": category, "licence_hash": evidence_hash,
            }))
    picked: list[tuple[Identity, dict]] = []
    pools = {category: iter(items) for category, items in sorted(by_category.items())}
    while pools and len(picked) < limit:
        for category in list(pools):
            item = next(pools[category], None)
            if item is None:
                del pools[category]
                continue
            picked.append(item)
            if len(picked) >= limit:
                break
    return picked


def _businesses_per_phone(session: Session) -> Counter:
    """How many different businesses each phone is listed for, from business records and licence
    records both. A phone shared by several (a chain, a property manager, an answering service)
    can't tell them apart."""
    owners: dict[str, set[str]] = defaultdict(set)
    for business_id, phone in session.execute(select(BusinessModel.id, BusinessModel.phone).where(
            BusinessModel.phone.is_not(None), BusinessModel.status == "active")):
        if key := _phone_key(phone):
            owners[key].add(business_id)
    for business_id, evidence in session.execute(
            select(BusinessAttributeModel.business_id, BusinessAttributeModel.evidence)
            .join(BusinessModel, BusinessModel.id == BusinessAttributeModel.business_id)
            .where(BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessModel.status == "active")):
        if key := _phone_key((evidence or {}).get("phone")):
            owners[key].add(business_id)
    return Counter({key: len(ids) for key, ids in owners.items()})


def outcome(result: PresenceResult) -> str:
    if result.confirmed:
        return "confirmed"
    if result.found:
        return "only_unverified"
    if result.page_limit_reached:
        return "page_limit_reached"
    if not result.search_calls:
        return "not_guessed"  # Only guessed domains were tried: that says nothing about other sites.
    failed_searches = sum(error.startswith("search:") for error in result.errors)
    return "search_failed" if failed_searches == result.search_calls else "nothing_found"


def preview_record(identity: Identity, licence: dict, result: PresenceResult) -> dict:
    return {
        "business_id": identity.business_id, "name": identity.name, **licence,
        "shared_phone": identity.shared_phone, "outcome": outcome(result), "queries": result.queries,
        "search_calls": result.search_calls, "pages_read": result.pages_read, "errors": result.errors,
        "page_limit_reached": result.page_limit_reached, "guesses_read": result.guesses_read,
        "pages": [{
            "url": item.url, "found_url": item.found_url, "kind": item.kind, "status": item.status,
            "matched_on": item.matched_on, "evidence": item.evidence, "emails": item.emails,
            "via": item.via, "judged": item.judged, "judge_reason": item.judge_reason,
            "approved": None,
        } for item in result.found],
        # Pages that matched the record but the AI showed to be another business: not proposed, kept to check
        # the AI against.
        "judge_rejected": result.judge_rejected,
        "reviewed": False, "previewed_at": utcnow().isoformat(),
    }


def run_preview(session: Session, finder: PresenceFinder, limit: int, out: IO[str]) -> dict:
    records, stopped = [], None
    for identity, licence in pilot_identities(session, limit):
        try:
            result = finder.find(identity)
        except SearchUnavailable as error:
            stopped = str(error)
            break
        record = preview_record(identity, licence, result)
        records.append(record)
        out.write(json.dumps(record) + "\n")
        out.flush()
    # The finder's count includes the refused search that stopped the run, which no record holds.
    return {**summarize_preview(records), "stopped": stopped, "search_calls": finder.search_calls}


def summarize_preview(records: list[dict]) -> dict:
    """Automatic labels only: what the finder proposed, before anyone checked it."""
    confirmed = [page for record in records for page in record["pages"] if page["status"] == "confirmed"]
    return {
        "businesses": len(records),
        "outcomes": dict(Counter(record["outcome"] for record in records)),
        "search_calls": sum(record["search_calls"] for record in records),
        "pages_read": sum(record["pages_read"] for record in records),
        "businesses_at_page_limit": sum(record["page_limit_reached"] for record in records),
        "proposed_pages": dict(Counter(page["kind"] for page in confirmed)),
        "businesses_with_proposed_website": sum(
            any(page["status"] == "confirmed" and page["kind"] == "website" for page in record["pages"])
            for record in records),
        "businesses_with_email": sum(any(page["emails"] for page in record["pages"]) for record in records),
        "found_by_guess": sum(any(page["status"] == "confirmed" and page.get("via") == "guess"
                                  for page in record["pages"]) for record in records),
        "judge_rejected_pages": sum(len(record.get("judge_rejected") or []) for record in records),
        "confirmed_by_category": {
            category: f"{sum(r['outcome'] == 'confirmed' for r in records if r['category'] == category)}/"
                      f"{sum(r['category'] == category for r in records)}"
            for category in sorted({record["category"] for record in records})
        },
    }


def apply_reviewed(session: Session, records: Iterable[dict]) -> dict:
    """Store what a reviewer decided. Makes no searches and reads no pages.

    A record is stored only when every page the finder confirmed has a decision (approved true or
    false). A record with nothing approved is stored as "nothing found" only when the search really
    ran and found nothing or only rejected pages; failed searches and unreadable pages leave the
    business unchecked, so a later run tries it again."""
    counts = Counter()
    proposed = approved_count = rejected_count = 0
    searches = 0
    for record in records:
        if not record.get("reviewed"):
            counts["not_reviewed"] += 1
            continue
        pages = [page for page in record.get("pages", []) if page.get("status") == "confirmed"]
        if any(page.get("approved") not in (True, False) for page in pages):
            counts["incomplete"] += 1
            continue
        searches += int(record.get("search_calls") or 0)
        approved = [page for page in pages if page.get("approved") is True]
        proposed += len(pages)
        approved_count += len(approved)
        rejected_count += len(pages) - len(approved)
        search_failed = any(str(error).startswith("search:") for error in record.get("errors") or [])
        unread = any(page.get("status") != "confirmed" for page in record.get("pages", []))
        # Older previews cannot establish whether a capped search left pages unread.
        if not approved and (record.get("outcome") not in ("confirmed", "nothing_found") or search_failed or unread
                             or record.get("page_limit_reached") is not False):
            counts["left_for_retry"] += 1
            continue
        # Locked so a licence refresh or another apply can't change these rows between the checks and the write.
        licence = session.scalar(select(BusinessAttributeModel).where(
            BusinessAttributeModel.attribute_key == ATTRIBUTE,
            BusinessAttributeModel.business_id == record["business_id"],
            BusinessAttributeModel.source_external_id == record.get("licence_number"),
        ).with_for_update())
        business = session.get(BusinessModel, record["business_id"], with_for_update=True)
        if (licence is None or business is None or business.status != "active"
                or licence.evidence_hash != record.get("licence_hash") or not licence_in_force(licence.evidence)):
            counts["skipped_licence_changed"] += 1
            continue
        if _newer_check_exists(session, business.id, record.get("previewed_at")):
            counts["skipped_newer_check"] += 1
            continue
        had_website = bool(business.website_url)
        _store(session, business, approved)
        counts["stored"] += 1
        counts["website_set"] += not had_website and bool(business.website_url)
    session.commit()
    websites = counts["website_set"]
    return {
        **dict(counts),
        "proposed_pages": proposed, "approved_pages": approved_count, "false_matches": rejected_count,
        "search_calls": searches,
        "searches_per_confirmed_website": round(searches / websites, 1) if websites else None,
    }


def _newer_check_exists(session: Session, business_id: str, previewed_at: str | None) -> bool:
    """Whether a check stored after this preview was made exists; then this older result must not replace it.
    A record without a preview time can't be ordered, so it never replaces an existing check."""
    stored = session.scalar(select(BusinessAttributeModel.observed_at).where(
        BusinessAttributeModel.business_id == business_id, BusinessAttributeModel.attribute_key == FACT_KEY))
    if stored is None:
        return False
    if not previewed_at:
        return True
    previewed = datetime.fromisoformat(previewed_at)
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=timezone.utc)
    if previewed.tzinfo is None:
        previewed = previewed.replace(tzinfo=timezone.utc)
    return stored >= previewed


def _store(session: Session, business: BusinessModel, approved: list[dict]) -> None:
    now = utcnow()
    presences = [{"url": page["url"], "kind": page["kind"], "matched_on": page.get("matched_on") or [],
                  "emails": page.get("emails") or [], "evidence": page.get("evidence") or ""} for page in approved]
    payload = {"presences": presences, "reviewed": True}
    BusinessAttributeRepository(session).upsert(business.id, BusinessAttributeValue(
        key=FACT_KEY, value=presences, observed_at=now, expires_at=now + timedelta(days=FACT_DAYS),
        source_provider=SOURCE, source_url=(presences[0]["url"][:1000] if presences else None), evidence=payload,
        evidence_hash=sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
    ))
    website = next((page for page in presences if page["kind"] == "website"), None)
    if website is not None and not business.website_url and len(website["url"]) <= 1000:
        business.website_url = website["url"]


def main() -> None:
    from app.config import get_settings
    from db.session import Database
    from tools.search import SearchTool

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview")
    preview.add_argument("--limit", type=int, default=100)
    preview.add_argument("--max-searches", type=int, default=DEFAULT_SEARCH_BUDGET)
    preview.add_argument("--out", help="File for the per-business lines. Default: standard output.")
    preview.add_argument("--guess-only", action="store_true",
                         help="Only try domains named like each business: no search credits are spent.")
    preview.add_argument("--judge", action="store_true",
                         help="Ask the AI whether each matching page is the business, and what kind of page it is.")
    apply = commands.add_parser("apply")
    apply.add_argument("reviewed", help='The reviewed preview file, or "-" for standard input.')
    args = parser.parse_args()
    settings = get_settings()
    database = Database(settings.database_url)
    with database.session_factory() as session:
        if args.command == "preview":
            search = None if args.guess_only else SearchTool(
                endpoint=settings.search_api_endpoint, api_key=settings.search_api_key,
                provider=settings.search_provider, timeout_seconds=settings.request_timeout_seconds,
                require_config=True)
            judge = None
            if args.judge:
                from ai_controls.service import AIControl
                from app.dependencies import create_app_services

                services = create_app_services(settings)
                judge = presence_judge_from_ai(AIControl(settings, services.db.session_factory, services.llm))
            finder = PresenceFinder(search, search_budget=args.max_searches, judge=judge)
            out = open(args.out, "w", encoding="utf-8") if args.out else sys.stdout
            try:
                summary = run_preview(session, finder, args.limit, out)
            finally:
                if args.out:
                    out.close()
            session.rollback()  # The preview never writes.
            print(json.dumps({"step": "preview", "search_provider": settings.search_provider, **summary},
                             indent=2), file=sys.stderr if not args.out else sys.stdout, flush=True)
        else:
            source = sys.stdin if args.reviewed == "-" else open(args.reviewed, encoding="utf-8")
            with source:
                records = [json.loads(line) for line in source if line.strip()]
            print(json.dumps({"step": "apply", **apply_reviewed(session, records)}, indent=2), flush=True)


if __name__ == "__main__":
    main()
