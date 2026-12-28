"""Import and search the City of Toronto's licensed business locations."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
import io
import json
import re
from urllib.request import urlopen

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from business_attributes.source_payloads import source_payload_attribute_key
from canonical.normalization import normalize_business_name, normalize_phone
from db.models import BusinessAttributeModel, BusinessModel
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
PERSONAL_TYPES = {
    "hairstyling": ("hair salon", "hairstyling", "barber"),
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

    def evidence(self) -> dict:
        return {
            "company_name": self.name,
            "address": f"{self.street}, Toronto, ON {self.postal}",
            "geography": "Toronto, Ontario",
            "phone": self.phone,
            "licence_number": self.licence_id,
            "licence_category": self.category,
            "licence_issued": self.issued,
            "licence_updated": self.updated,
            "listing_types": self.types,
            "source_url": SOURCE_PAGE,
            "attribution": ATTRIBUTION,
        }


def supports_place(place: str | None) -> bool:
    return (place or "").casefold().strip() in {"toronto", "toronto, ontario", "ontario"}


def _identity(name: str, address: str | None) -> tuple[str, str, str] | None:
    match = POSTAL.search(address or "")
    if not match:
        return None
    street = re.sub(r"[^\w]+", " ", address.split(",", 1)[0].casefold()).strip()
    return normalize_business_name(name), street, "".join(match.groups()).upper()


def _read_licences(content: bytes) -> dict[str, list[Licence]]:
    groups: dict[str, list[Licence]] = defaultdict(list)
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
        if category not in CATEGORIES or row["Cancel Date"].strip():
            continue
        name = row["Operating Name"].strip()
        street = row["Licence Address Line 1"].strip()
        licence_id = row["Licence No."].strip()
        postal = POSTAL.search(row["Licence Address Line 3"])
        locality = row["Licence Address Line 2"].split(",", 1)[0].strip().casefold()
        if not name or not street or not licence_id or not postal or locality != "toronto":
            continue
        postal_code = " ".join(postal.groups()).upper()
        location = _identity(name, f"{street}, {postal_code}")
        if location in seen_locations or licence_id in seen_licences:
            continue
        if not location or not location[0] or len(name) > 255:
            continue
        seen_locations.add(location)
        seen_licences.add(licence_id)
        types = CATEGORIES[category]
        if category == "PERSONAL SERVICES SETTINGS":
            endorsements = (part.strip().casefold() for part in row["Endorsements"].split(";"))
            types += tuple(kind for endorsement in endorsements for kind in PERSONAL_TYPES.get(endorsement, ()))
        phone = row["Business Phone"].strip()
        phone = normalize_phone(phone) if len(re.sub(r"\D", "", phone)) in {10, 11} else None
        groups[category].append(Licence(
            licence_id, name, street, postal_code, category, types, phone,
            row["Issued"].strip(), row["Last Record Update"].strip(),
        ))
    return groups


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
            key = _identity(licence.name, licence.evidence()["address"])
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


def apply_import(session: Session, plan) -> None:
    now = utcnow()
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


def indexed_licence_ids(session: Session, *, term: str, place: str, limit: int) -> list[str]:
    if not supports_place(place) or not term:
        return []
    rows = session.execute(
        select(BusinessModel.id, BusinessAttributeModel.value_text, BusinessAttributeModel.evidence)
        .join(BusinessAttributeModel, BusinessModel.id == BusinessAttributeModel.business_id)
        .where(BusinessAttributeModel.attribute_key == ATTRIBUTE, BusinessAttributeModel.source_provider == SOURCE,
               BusinessModel.status == "active")
        .order_by(BusinessAttributeModel.source_external_id, BusinessModel.id)
    )
    return [
        business_id for business_id, name, evidence in rows
        if check_type_fit(term, name=name or "", provider_id=SOURCE, raw=evidence).status == "fits"
    ][:limit]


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
    groups = _read_licences(content)
    database = Database(get_settings().database_url)
    with database.session_factory.begin() as session:
        if args.apply_preview:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("LOCK TABLE business_attributes, businesses IN SHARE ROW EXCLUSIVE MODE"))
        else:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        plan, summary = import_plan(session, groups, args.limit)
        payload = [(asdict(licence), existing_id) for licence, existing_id in plan]
        preview_id = sha256(json.dumps([args.limit, summary, payload], sort_keys=True).encode()).hexdigest()
        if args.apply_preview:
            if args.apply_preview != preview_id:
                raise ValueError("The import plan changed. Generate a fresh preview.")
            apply_import(session, plan)
            count = session.scalar(
                select(func.count()).select_from(BusinessAttributeModel)
                .where(BusinessAttributeModel.attribute_key == ATTRIBUTE)
            )
            if count != summary["already_imported"] + len(plan):
                raise ValueError("The saved registry count does not match the preview.")
    print(json.dumps({"applied":bool(args.apply_preview),"preview_id":preview_id, **summary}, sort_keys=True),flush=True)


if __name__ == "__main__":
    main()
