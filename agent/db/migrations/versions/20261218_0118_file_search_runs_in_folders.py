"""File finished Find leads runs that found leads into folders, as new runs now are.

Mirrors search_specs.service.file_run_in_folder for runs that finished before it
existed: runs with the same audiences share a folder, an existing folder of the
same name is reused, otherwise a folder is created.
"""

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "20261218_0118"
down_revision = "20261217_0117"
branch_labels = None
depends_on = None

FOLDER_NAME_LIMIT = 100


def _group(inputs: dict, fallback: str) -> str:
    audiences = (inputs.get("search_spec") or {}).get("audiences") or []
    labels = [str(item["label"]) for item in audiences if item.get("selected", True) and item.get("label")]
    return " + ".join(labels) or fallback


def _folder_name(group: str) -> str:
    if len(group) <= FOLDER_NAME_LIMIT:
        return group
    return group[:FOLDER_NAME_LIMIT - 1].rsplit(" ", 1)[0].rstrip(" +") + "…"


def upgrade() -> None:
    connection = op.get_bind()
    metadata = sa.MetaData()
    campaigns = sa.Table(
        "campaigns", metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("product_id", sa.String(255)),
        sa.Column("name", sa.String(255)),
        sa.Column("status", sa.String(64)),
        sa.Column("source_inputs", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    products = sa.Table(
        "products", metadata,
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.String(255)),
    )
    folders = sa.Table(
        "audience_folders", metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("workspace_id", sa.String(255)),
        sa.Column("product_id", sa.String(255)),
        sa.Column("niche_id", sa.String(64)),
        sa.Column("name", sa.String(100)),
        sa.Column("sort_order", sa.Integer),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )

    workspaces = dict(connection.execute(sa.select(products.c.id, products.c.workspace_id)).all())
    rows = connection.execute(
        sa.select(campaigns.c.id, campaigns.c.product_id, campaigns.c.name, campaigns.c.status, campaigns.c.source_inputs)
        .order_by(campaigns.c.created_at)
    ).all()
    chosen: dict[tuple[str, str], str] = {}
    for run_id, product_id, run_name, status, inputs in rows:
        inputs = inputs or {}
        matched = int((inputs.get("buyer_progress") or {}).get("matched") or 0)
        if (inputs.get("search_spec_version") is None or inputs.get("folder_id")
                or status != "completed" or not matched or product_id not in workspaces):
            continue
        group = _group(inputs, run_name or "Search")
        key = group.casefold()
        name = _folder_name(group)
        folder_id = chosen.get((product_id, key))
        if folder_id is None:
            folder_id = connection.execute(sa.select(folders.c.id).where(
                folders.c.workspace_id == workspaces[product_id],
                folders.c.product_id == product_id,
                sa.func.lower(folders.c.name) == name.lower(),
            )).scalar()
        if folder_id is None:
            folder_id = f"audience_folder_{uuid4().hex}"
            max_order = connection.execute(sa.select(sa.func.max(folders.c.sort_order)).where(
                folders.c.workspace_id == workspaces[product_id], folders.c.product_id == product_id,
            )).scalar()
            now = datetime.now(UTC)
            connection.execute(folders.insert().values(
                id=folder_id, workspace_id=workspaces[product_id], product_id=product_id, niche_id=None,
                name=name, sort_order=int(max_order or 0) + 1, created_at=now, updated_at=now,
            ))
        chosen[(product_id, key)] = folder_id
        connection.execute(campaigns.update().where(campaigns.c.id == run_id).values(
            source_inputs={**inputs, "folder_id": folder_id, "folder_group": key},
        ))


def downgrade() -> None:
    # Folders stay: they may have been renamed or reused since. Runs simply keep their folder id.
    pass
