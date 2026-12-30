"""Regenerate migrations/versions/001_initial_schema.sql from app/models.py.

Run only when intentionally changing the initial schema; review the diff before
committing. Existing databases use incremental migration files instead.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

import app.models  # noqa: F401 - populates metadata
from app.models import db


def main() -> None:
    lines = [
        "-- FindIt AI initial schema (SRS section 8)",
        "-- Generated from app/models.py; applied via: flask --app run db-upgrade",
        "",
    ]
    for table in db.metadata.sorted_tables:
        lines.append(str(CreateTable(table).compile(dialect=sqlite.dialect())).strip() + ";")
        for index in table.indexes:
            lines.append(str(CreateIndex(index).compile(dialect=sqlite.dialect())).strip() + ";")
        lines.append("")
    lines.extend(
        [
            "CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON audit_logs",
            "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;",
            "",
            "CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON audit_logs",
            "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;",
            "",
        ]
    )
    target = Path(__file__).resolve().parent / "versions" / "001_initial_schema.sql"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {target} ({len(lines)} lines)")


if __name__ == "__main__":
    main()
