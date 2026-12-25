"""Add the website_branch_page fact: a business listed with one branch's page on a larger company's site.

Searches can then put a chain, franchise or national firm's branches last, or leave them out. A business
is a branch when its listed address is one branch's page and another business at another address lists
the same site (business_attributes.branch_pages). This fills the fact in for businesses already indexed;
new ones get it when they are recorded. An address that can't be read is skipped. Only adds rows.

Revision ID: 20261224_0120
Revises: 20261222_0119
Create Date: 2026-12-24
"""

from collections import defaultdict
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

from business_attributes.branch_pages import classify_site, site_domain
from shared.utils import new_id

revision = "20261224_0120"
down_revision = "20261222_0119"
branch_labels = None
depends_on = None

KEY = "website_branch_page"
DEFINITION_ID = f"attribute_{KEY}"


def upgrade() -> None:
    bind = op.get_bind()
    definitions = sa.Table("signal_definitions", sa.MetaData(), autoload_with=bind)
    attributes = sa.Table("business_attributes", sa.MetaData(), autoload_with=bind)
    businesses = sa.Table("businesses", sa.MetaData(), autoload_with=bind)
    now = datetime.now(timezone.utc)
    if bind.execute(sa.select(definitions.c.id).where(definitions.c.key == KEY)).first() is None:
        bind.execute(definitions.insert().values(
            id=DEFINITION_ID, key=KEY, label="Website is a branch page of a larger company",
            description="The listed website is one branch's page on a larger company's site that another business lists too.",
            value_type="boolean", category="classification", status="derived", collector_key=None,
            extractor_key=None, freshness_days=365, opportunity_direction="none", config={}, version=1,
            created_at=now, updated_at=now,
        ))
    definition_id = bind.execute(sa.select(definitions.c.id).where(definitions.c.key == KEY)).scalar_one()
    has_fact = set(bind.execute(sa.select(attributes.c.business_id).where(attributes.c.attribute_key == KEY)).scalars())
    rows = bind.execute(sa.select(
        businesses.c.id, businesses.c.website_url, businesses.c.domain, businesses.c.address,
    ).where(businesses.c.website_url.is_not(None))).all()
    # Each site is judged whole, as indexing does (business_attributes.branch_pages.classify_site).
    sites: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
    for business_id, url, domain, address in rows:
        sites[domain or site_domain(url) or business_id].append((business_id, url, address))
    verdicts: dict[str, bool | None] = {}
    for listings in sites.values():
        verdicts.update(classify_site(listings))
    values = [
        {"id": new_id("business_attribute"), "business_id": business_id, "attribute_key": KEY,
         "signal_definition_id": definition_id, "value_type": "boolean", "value_boolean": verdicts[business_id],
         "confidence": 90, "observed_at": now, "evidence": {"website_url": url, "domain": domain or site_domain(url)},
         "created_at": now, "updated_at": now}
        for business_id, url, domain, _ in rows
        if business_id not in has_fact and verdicts.get(business_id) is not None
    ]
    for start in range(0, len(values), 1000):
        bind.execute(attributes.insert(), values[start:start + 1000])


def downgrade() -> None:
    bind = op.get_bind()
    definitions = sa.Table("signal_definitions", sa.MetaData(), autoload_with=bind)
    attributes = sa.Table("business_attributes", sa.MetaData(), autoload_with=bind)
    bind.execute(attributes.delete().where(attributes.c.attribute_key == KEY))
    bind.execute(definitions.delete().where(definitions.c.key == KEY))
