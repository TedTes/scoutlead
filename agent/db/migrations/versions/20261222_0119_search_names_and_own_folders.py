"""Name Find leads searches briefly, group their re-runs, and leave folders to the user.

Runs get the search_key and search_name new runs get (search_specs.naming). A
search keeps a name the user gave one of its runs; otherwise it gets a short
name. Folders ScoutLead created for runs are removed when they still carry the
name it gave them, hold no saved searches, and were created after the first run
filed in them (ScoutLead made a folder when it filed a run; a folder that existed
before then was the user's, reused because of its name). Their runs stay in the
searches list. Anything less certain is kept.
"""

import re

import sqlalchemy as sa
from alembic import op

from search_specs.naming import distinguishing_filter, old_auto_name, search_key, search_name

revision = "20261222_0119"
down_revision = "20261218_0118"
branch_labels = None
depends_on = None

FOLDER_NAME_LIMIT = 100


def _auto_folder_name(group: str) -> str:
    if len(group) <= FOLDER_NAME_LIMIT:
        return group
    return group[:FOLDER_NAME_LIMIT - 1].rsplit(" ", 1)[0].rstrip(" +") + "…"


def _naive(value):
    """Compare times the same way whether the database returns them with a time zone or without."""
    return value.replace(tzinfo=None) if getattr(value, "tzinfo", None) else value


def _given_by_scoutlead(name: str, inputs: dict) -> bool:
    """The run still has the long name ScoutLead gave it (perhaps with a number added to keep it unique)."""
    auto = old_auto_name(inputs)
    return not name or bool(auto) and re.fullmatch(re.escape(auto[:230]) + r"(?: \d+)?", name) is not None


def upgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    campaigns = sa.Table(
        "campaigns", metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("product_id", sa.String(255)),
        sa.Column("name", sa.String(255)),
        sa.Column("source_inputs", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    folders = sa.Table(
        "audience_folders", metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("niche_id", sa.String(64)),
        sa.Column("name", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    territories = sa.Table(
        "territories", metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("folder_id", sa.String(64)),
    )

    rows, created = [], {}
    for run_id, product_id, name, inputs, created_at in connection.execute(
        sa.select(campaigns.c.id, campaigns.c.product_id, campaigns.c.name, campaigns.c.source_inputs,
                  campaigns.c.created_at).order_by(campaigns.c.created_at.desc())
    ).all():
        if (inputs or {}).get("search_spec_version") is not None:
            rows.append((run_id, product_id, name or "", dict(inputs or {})))
            created[run_id] = created_at

    # Name each search once, newest run first: a name the user gave any of its runs wins.
    names: dict[tuple[str, str], str] = {}
    taken: dict[str, set[str]] = {}
    groups: dict[tuple[str, str], list] = {}
    for row in rows:
        _, product_id, _, inputs = row
        key = inputs.get("search_key") or search_key(inputs)
        groups.setdefault((product_id, key), []).append(row)
    for (product_id, key), members in groups.items():
        given = next((inputs.get("search_name") or name for _, _, name, inputs in members
                      if inputs.get("search_name") or not _given_by_scoutlead(name, inputs)), None)
        if given:
            names[(product_id, key)] = given
            taken.setdefault(product_id, set()).add(given.casefold())
    for (product_id, key), members in groups.items():
        if (product_id, key) in names:
            continue
        inputs = members[0][3]
        spec = inputs.get("search_spec") or {}
        name = search_name(spec, inputs.get("search_places") or [])
        used = taken.setdefault(product_id, set())
        if name.casefold() in used and (extra := distinguishing_filter(spec)):
            name = f"{name} · {extra}"
        base, number = name, 2
        while name.casefold() in used:
            name, number = f"{base} ({number})", number + 1
        used.add(name.casefold())
        names[(product_id, key)] = name

    # Folders ScoutLead made: still the name it gave them, no saved searches inside, not a trade folder.
    holding = {folder_id for (folder_id,) in connection.execute(
        sa.select(territories.c.folder_id).where(territories.c.folder_id.is_not(None)).distinct()
    )}
    folder_rows = {folder_id: (niche_id, name, made) for folder_id, niche_id, name, made in connection.execute(
        sa.select(folders.c.id, folders.c.niche_id, folders.c.name, folders.c.created_at)
    )}
    first_filed: dict[str, object] = {}
    for run_id, _, _, inputs in rows:
        folder_id = inputs.get("folder_id")
        if folder_id and created.get(run_id) is not None:
            at = _naive(created[run_id])
            first_filed[folder_id] = min(first_filed.get(folder_id, at), at)
    automatic = set()
    for _, _, _, inputs in rows:
        folder_id, group = inputs.get("folder_id"), inputs.get("folder_group")
        folder = folder_rows.get(folder_id)
        if folder and group and folder[0] is None and folder_id not in holding \
                and folder[1].casefold() == _auto_folder_name(group).casefold() \
                and folder[2] is not None and folder_id in first_filed \
                and _naive(folder[2]) >= first_filed[folder_id]:
            automatic.add(folder_id)
    # A folder also holding a run filed by hand, or the user renamed, keeps everything.
    for _, _, _, inputs in rows:
        if inputs.get("folder_id") in automatic and not inputs.get("folder_group"):
            automatic.discard(inputs["folder_id"])

    for run_id, product_id, _, inputs in rows:
        key = inputs.get("search_key") or search_key(inputs)
        updated = {**inputs, "search_key": key, "search_name": names[(product_id, key)]}
        if inputs.get("folder_id") in automatic:
            updated.pop("folder_id", None)
            updated.pop("folder_group", None)
        if updated != inputs:
            connection.execute(campaigns.update().where(campaigns.c.id == run_id).values(source_inputs=updated))
    if automatic:
        connection.execute(folders.delete().where(folders.c.id.in_(automatic)))


def downgrade() -> None:
    # Names and keys are additive; removed folders aren't recreated (0118 can file runs again if needed).
    pass
