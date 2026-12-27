#!/usr/bin/env python3
"""Preview the Google Places data cleanup across all products."""

import argparse
import json
from pathlib import Path
import sys

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from app.config import get_settings  # noqa: E402
from db.session import Database  # noqa: E402
from quality.discovery_reset import apply_reset, build_reset_plan  # noqa: E402


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-products", action="store_true", required=True,
                        help="Acknowledge the scope of the shared business index.")
    parser.add_argument("--apply-preview", metavar="PREVIEW_ID", help="Apply an approved preview while writers are stopped.")
    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(settings.database_url)
    try:
        with db.session_factory.begin() as session:
            if args.apply_preview:
                if db.engine.dialect.name == "postgresql":
                    session.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
                report = apply_reset(session, preview_id=args.apply_preview)
            else:
                if db.engine.dialect.name == "postgresql":
                    session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                report = build_reset_plan(session).report
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    finally:
        db.engine.dispose()
    print(json.dumps({"applied": bool(args.apply_preview), **report}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
