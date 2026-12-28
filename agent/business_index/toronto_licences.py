"""Import and search the City of Toronto's licensed business locations.

Each run reads the whole feed. New licences are added up to the cap; licences already imported are
reconciled with the feed: a changed name, address or category updates the licence record, and a
cancelled licence stops counting as discovery evidence. A business is never closed or deleted here:
a cancelled licence doesn't prove the business stopped trading. Business fields are updated only for
businesses known from the licence alone, so fields from other sources are kept.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import io
import json
import re
from urllib.request import urlopen

from sqlalchemy import exists, func, select, text
from sqlalchemy.orm import Session

from business_attributes.source_payloads import source_payload_attribute_key
from canonical.normalization import normalize_business_name, normalize_phone
from db.models import BusinessAttributeModel, BusinessModel, LeadModel, SourceItemModel
from search_specs.type_fit import check_type_fit
from shared.utils import new_id, utcnow
from source_providers.catalog import TORONTO_LICENCES_PROVIDER_ID

SOURCE = TORONTO_LICENCES_PROVIDER_ID
SOURCE_PAGE = "https://open.toronto.ca/dataset/municipal-licensing-and-standards-business-licences-and-permits/"
CSV_URL = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/57b2285f-4f80-45fb-ae3e-41a02c3a137f/"
           "resource/54bddc5e-92d9-4102-89c1-43e82f8f4d2d/download/business-licences-data.csv")
ATTRIBUTION = "Contains information licensed under the Open Government Licence – Toronto."
ATTRIBUTE = source_payload_attribute_key(SOURCE)
POSTAL = re.compile(r"\b([A-Z]\d[A-Z])\s?(\d[A-Z]\d)\b", re.I)
CATEGORIES = {
    "EATING OR DRINKING ESTABLISHMENT": ("restaurant", "dining"),
    "TAKE-OUT OR RETAIL FOOD ESTABLISHMENT": ("takeout restaurant", "food retailer"),
    "PERSONAL SERVICES SETTINGS": ("personal services",),
    "PUBLIC GARAGE": ("auto repair shop", "garage"),
    "BUILDING RENOVATOR": ("renovation contractor", "remodeler"),
    "PLUMBING CONTRACTOR": ("plumber", "plumbing contractor"),
    "PLUMBING & HEATING CONTRACTOR": ("plumber", "HVAC", "heating contractor"),
    "HEATING CONTRACTOR": ("HVAC", "heating contractor"),
    "LAUNDRY PREMISES": ("laundry", "laundromat", "dry cleaner"),
    "COMMERCIAL PARKING LOT": ("commercial parking lot",),
    "DRIVING SCHOOL OPERATOR (B)": ("driving school",),
    "SECOND-HAND SHOP": ("second hand shop", "thrift store"),
    "ENTERTAINMENT PLACE OF ASSEMBLY": ("entertainment venue", "event venue"),
    "DRIVEWAY PAVING CONTRACTOR": ("paving contractor", "driveway paving"),
}
# Sources whose fields don't make a business "known from more than its licence".
NON_IDENTITY_SOURCES = frozenset({SOURCE, "website"})
PERSONAL_TYPES = {
    # "barber" is added only when the business name says so: the hairstyling endorsement covers both.
    "hairstyling": ("hair salon", "hairstyling"),
    "manicure and pedicure": ("nail salon", "manicure", "pedicure"),
    "aesthetics": ("beauty salon", "esthetician"),
    "tattoo": ("tattoo shop",),
    "body piercing": ("piercing studio",),
    "electrolysis": ("electrolysis",),
}


@dataclass(frozen=True)
class Licence:
    licence_id: str
    name: str
    street: str
    postal: str
    category: str
    types: tuple[str, ...]
    phone: str | None
    issued: str
    updated: str

    @property
    def full_address(self) -> str:
        return f"{self.street}, Toronto, ON {self.postal}"

    def evidence(self) -> dict:
        return {
            "company_name": self.name,
            "address": self.full_address,
            "geography": "Toronto, Ontario",
            "phone": self.phone,
            "licence_number": self.licence_id,
            "licence_category": self.category,
            "licence_issued": self.issued,
            "licence_updated": self.updated,
            "listing_types": list(self.types),
            "source_url": SOURCE_PAGE,
            "attribution": ATTRIBUTION,
        }


@dataclass
class Feed:
    """One read of the City feed."""
    new: dict[str, list[Licence]]  # Category -> licences to import, one per licence number and location.
    current: dict[str, Licence]  # Every in-scope licence in the feed, by licence number.
    cancelled: dict[str, str]  # In-scope licence number -> cancel date.
    dropped_localities: Counter  # Rows skipped because the address isn't recorded as "Toronto".
    # In-scope licence number -> the place it is now recorded in, when its postal code is outside Toronto: the
    # licence moved out of the area this source covers. Unlike a licence missing from the file, this is known.
    # A row whose locality isn't Toronto but gives no postal code outside it is not counted here.
    out_of_area: dict[str, str] = field(default_factory=dict)
    conflicting_geography: dict[str, set[str]] = field(default_factory=dict)  # Licence number -> postal codes.


def licence_in_force(evidence: dict | None) -> bool:
    """A licence record still counts as discovery evidence: not cancelled, not moved out of the area."""
    evidence = evidence or {}
    return not evidence.get("licence_cancelled") and not evidence.get("licence_out_of_area")


def supports_place(place: str | None) -> bool:
    return (place or "").casefold().strip() in {"toronto", "toronto, ontario", "ontario"}


def _identity(name: str, address: str | None) -> tuple[str, str, str] | None:
    match = POSTAL.search(address or "")
    if not match:
        return None
    street = re.sub(r"[^\w]+", " ", address.split(",", 1)[0].casefold()).strip()
    return normalize_business_name(name), street, "".join(match.groups()).upper()


def _read_licences(content: bytes) -> dict[str, list[Licence]]:
    return read_feed(content).new


def read_feed(content: bytes) -> Feed:
    groups: dict[str, list[Licence]] = defaultdict(list)
    current: dict[str, Licence] = {}
    cancelled: dict[str, str] = {}
    dropped_localities: Counter = Counter()
    out_of_area: dict[str, str] = {}
    conflicting_geography: dict[str, set[str]] = defaultdict(set)
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    required = {"Category", "Licence No.", "Operating Name", "Cancel Date", "Business Phone",
                "Licence Address Line 1", "Licence Address Line 2", "Licence Address Line 3",
                "Endorsements", "Issued", "Last Record Update"}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError("The Toronto licence feed columns changed.")
    seen_locations = set()
    seen_licences = set()
    for row in reader:
        category = row["Category"].strip()
        licence_id = row["Licence No."].strip()
        if category not in CATEGORIES or not licence_id:
            continue
        if cancel_date := row["Cancel Date"].strip():
            cancelled[licence_id] = cancel_date
            continue
        name = row["Operating Name"].strip()
        street = row["Licence Address Line 1"].strip()
        postal = POSTAL.search(row["Licence Address Line 3"])
        locality = row["Licence Address Line 2"].split(",", 1)[0].strip().casefold()
        non_toronto_postal = postal is not None and not postal.group(1).upper().startswith("M")
        if locality != "toronto":
            dropped_localities[locality or "(blank)"] += 1
            # Toronto postal codes all start with "M". The licence has moved only when the row gives a
            # postal code outside Toronto; a blank, placeholder or garbled locality is just unknown, so the
            # record keeps what it had until a readable row says otherwise.
            if non_toronto_postal:
                out_of_area[licence_id] = locality or "(blank)"
            continue
        if not postal:
            continue
        postal_code = " ".join(postal.groups()).upper()
        if non_toronto_postal:
            conflicting_geography[licence_id].add(postal_code)
            continue
        if not name or not street:
            continue
        location = _identity(name, f"{street}, {postal_code}")
        if not location or not location[0] or len(name) > 255:
            continue
        types = CATEGORIES[category]
        if category == "PERSONAL SERVICES SETTINGS":
            endorsements = (part.strip().casefold() for part in row["Endorsements"].split(";"))
            types += tuple(kind for endorsement in endorsements for kind in PERSONAL_TYPES.get(endorsement, ()))
            if "barber" in name.casefold():
                types += ("barber",)
        phone = row["Business Phone"].strip()
        phone = normalize_phone(phone) if len(re.sub(r"\D", "", phone)) in {10, 11} else None
        licence = Licence(
            licence_id, name, street, postal_code, category, types, phone,
            row["Issued"].strip(), row["Last Record Update"].strip(),
        )
        current.setdefault(licence_id, licence)
        if location in seen_locations or licence_id in seen_licences:
            continue
        seen_locations.add(location)
        seen_licences.add(licence_id)
        groups[category].append(licence)
    # A licence with an active Toronto row is in force, whatever other rows for it say.
    for licence_id in current:
        cancelled.pop(licence_id, None)
        out_of_area.pop(licence_id, None)
    return Feed(new=dict(groups), current=current, cancelled=cancelled, dropped_localities=dropped_localities,
                out_of_area=out_of_area, conflicting_geography=dict(conflicting_geography))


@dataclass(frozen=True)
class Change:
    """An imported licence whose record differs from the feed."""
    attribute_id: str
    business_id: str
    licence_id: str
    kind: str  # "updated", "cancelled" or "out_of_area"
    evidence: dict
    sync_business: bool  # The business is known from its licence alone, so its fields follow the licence.
    licence: Licence | None = None


def _licence_only(session: Session, business_ids: set[str]) -> set[str]:
    """Businesses with no source items and no facts from sources other than the licence."""
    if not business_ids:
        return set()
    others = set(session.scalars(select(BusinessAttributeModel.business_id).where(
        BusinessAttributeModel.business_id.in_(business_ids),
        BusinessAttributeModel.source_provider.not_in(NON_IDENTITY_SOURCES),
    )))
    others |= set(session.scalars(select(SourceItemModel.business_id).where(
        SourceItemModel.business_id.in_(business_ids))))
    return business_ids - others


def reconcile_plan(session: Session, feed: Feed) -> tuple[list[Change], dict]:
    """How imported licences differ from the feed. Licences missing from the feed are left alone:
    a partial or failed download must never change what was imported."""
    rows = list(session.scalars(select(BusinessAttributeModel).where(
        BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessAttributeModel.source_external_id.is_not(None),
    ).order_by(BusinessAttributeModel.source_external_id)))
    licence_only = _licence_only(session, {row.business_id for row in rows})
    changes: list[Change] = []
    missing = 0
    for row in rows:
        stored = dict(row.evidence or {})
        licence_id = row.source_external_id
        licence = feed.current.get(licence_id)
        if licence is not None:
            # In force in Toronto: the record follows the feed, which also clears an earlier cancellation or move.
            evidence = licence.evidence()
            if evidence != stored:
                changes.append(Change(row.id, row.business_id, licence_id, "updated", evidence,
                                      row.business_id in licence_only, licence))
            continue
        for kind, values in (("cancelled", feed.cancelled), ("out_of_area", feed.out_of_area)):
            if licence_id in values:
                flag = f"licence_{kind}"
                if stored.get(flag) != values[licence_id]:
                    changes.append(Change(row.id, row.business_id, licence_id, kind,
                                          {**stored, flag: values[licence_id]}, False))
                break
        else:
            if licence_id not in feed.conflicting_geography:
                missing += 1
    return changes, {
        "updated": sum(change.kind == "updated" for change in changes),
        "cancelled": sum(change.kind == "cancelled" for change in changes),
        "out_of_area": sum(change.kind == "out_of_area" for change in changes),
        "business_fields_updated": sum(change.sync_business for change in changes),
        "missing_from_feed": missing,
    }


def import_plan(session: Session, groups: dict[str, list[Licence]], limit: int):
    current = dict(session.execute(select(BusinessAttributeModel.source_external_id, BusinessAttributeModel.business_id)
        .where(BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessAttributeModel.source_external_id.is_not(None))).all())
    registered_business_ids = set(current.values())
    by_location: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    inactive_ids = set()
    for business_id, name, address, status in session.execute(
        select(BusinessModel.id, BusinessModel.display_name, BusinessModel.address, BusinessModel.status)
    ):
        if key := _identity(name, address):
            by_location[key].append(business_id)
        if status != "active":
            inactive_ids.add(business_id)
    pools = [iter(sorted(rows, key=lambda row: row.licence_id)) for _, rows in sorted(groups.items())]
    planned = []
    counts = Counter()
    while pools and len(current) + len(planned) < limit:
        next_pools = []
        for pool in pools:
            if len(current) + len(planned) >= limit:
                break
            licence = next(pool, None)
            if licence is None:
                continue
            next_pools.append(pool)
            if licence.licence_id in current:
                continue
            key = _identity(licence.name, licence.full_address)
            matches = by_location.get(key, [])
            if len(matches) > 1 or any(match in registered_business_ids or match in inactive_ids for match in matches):
                counts["skipped_existing_conflict"] += 1
                continue
            business_id = next(iter(matches), None)
            planned.append((licence, business_id))
            counts[licence.category] += 1
        pools = next_pools
    return planned, {
        "already_imported": len(current), "planned": len(planned),
        "new_businesses": sum(existing is None for _,existing in planned),
        "linked_existing": sum(existing is not None for _,existing in planned),
        "with_phone": sum(bool(licence.phone) for licence,_ in planned),
        "by_category": dict(counts),
    }


def apply_import(session: Session, plan, changes: list[Change] = ()) -> None:
    now = utcnow()
    for change in changes:
        row = session.get(BusinessAttributeModel, change.attribute_id)
        row.evidence = change.evidence
        row.evidence_hash = sha256(json.dumps(change.evidence, sort_keys=True).encode()).hexdigest()
        row.observed_at = now
        if change.licence is not None:
            row.value_text = change.licence.name
        if change.sync_business and change.licence is not None:
            business = session.get(BusinessModel, change.business_id)
            business.display_name = change.licence.name
            business.normalized_name = normalize_business_name(change.licence.name)
            business.address = change.licence.full_address
            business.phone = change.licence.phone
            business.last_seen_at = now
    observations = []
    for licence, existing_id in plan:
        evidence = licence.evidence()
        if existing_id is None:
            business = BusinessModel(
                id=new_id("business"),display_name=licence.name,normalized_name=normalize_business_name(licence.name),
                address=evidence["address"],geography=evidence["geography"],phone=licence.phone,
                first_seen_at=now,last_seen_at=now,
            )
            session.add(business)
        else:
            business = session.get(BusinessModel,existing_id)
        observations.append(BusinessAttributeModel(
            id=new_id("attribute"),business_id=business.id,attribute_key=ATTRIBUTE,value_type="text",
            value_text=licence.name,source_provider=SOURCE,source_external_id=licence.licence_id,
            source_url=SOURCE_PAGE,observed_at=now,evidence=evidence,
            evidence_hash=sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest(),
        ))
    session.flush()
    session.add_all(observations)
    session.flush()


def indexed_licence_ids(
    session: Session, *, term: str, place: str, limit: int, exclude_product_id: str | None = None,
    exclude_ids: set[str] = frozenset(),
) -> list[str]:
    """Up to ``limit`` licensed businesses of the searched kind. Businesses the product already has as
    leads are left out first, so each run reaches the next ones; cancelled licences don't count."""
    if not supports_place(place) or not term:
        return []
    statement = (
        select(BusinessModel.id, BusinessAttributeModel.evidence)
        .join(BusinessAttributeModel, BusinessModel.id == BusinessAttributeModel.business_id)
        .where(BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessAttributeModel.source_provider == SOURCE,
               BusinessModel.status == "active")
        .order_by(BusinessAttributeModel.source_external_id, BusinessModel.id)
    )
    if exclude_product_id:
        statement = statement.where(~exists(select(LeadModel.id).where(
            LeadModel.product_id == exclude_product_id, LeadModel.business_id == BusinessModel.id,
        )))
    found: list[str] = []
    for business_id, evidence in session.execute(statement):
        if len(found) >= limit:
            break
        if not licence_in_force(evidence) or business_id in found or business_id in exclude_ids:
            continue
        if check_type_fit(term, name="", provider_id=SOURCE, raw=evidence).status == "fits":
            found.append(business_id)
    return found


def main() -> None:
    from app.config import get_settings
    from db.session import Database

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, required=True, help="Total registry records to retain.")
    parser.add_argument("--apply-preview")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    with urlopen(CSV_URL, timeout=25) as response:
        content = response.read(48_000_001)
    if len(content) > 48_000_000:
        raise ValueError("The Toronto licence file exceeds the import size limit.")
    feed = read_feed(content)
    database = Database(get_settings().database_url)
    with database.session_factory.begin() as session:
        if args.apply_preview:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("LOCK TABLE business_attributes, businesses IN SHARE ROW EXCLUSIVE MODE"))
        else:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        plan, summary = import_plan(session, feed.new, args.limit)
        changes, reconciled = reconcile_plan(session, feed)
        summary = {**summary, "reconciled": reconciled,
                   "dropped_localities": dict(feed.dropped_localities.most_common(20)),
                   "conflicting_geography": len(feed.conflicting_geography),
                   "conflicting_licences": {number: sorted(codes) for number, codes in feed.conflicting_geography.items()}}
        payload = [(asdict(licence), existing_id) for licence, existing_id in plan]
        change_payload = [(change.attribute_id, change.kind, change.evidence, change.sync_business)
                          for change in changes]
        preview_id = sha256(json.dumps([args.limit, summary, payload, change_payload], sort_keys=True,
                                       default=str).encode()).hexdigest()
        if args.apply_preview:
            if args.apply_preview != preview_id:
                raise ValueError("The import plan changed. Generate a fresh preview.")
            apply_import(session, plan, changes)
            count = session.scalar(
                select(func.count()).select_from(BusinessAttributeModel)
                .where(BusinessAttributeModel.attribute_key == ATTRIBUTE)
            )
            if count != summary["already_imported"] + len(plan):
                raise ValueError("The saved registry count does not match the preview.")
    print(json.dumps({"applied":bool(args.apply_preview),"preview_id":preview_id, **summary}, sort_keys=True),flush=True)


if __name__ == "__main__":
    main()
