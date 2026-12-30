"""Simple, version-controlled SQLite migration runner.

Each file in migrations/versions/*.sql is applied once, in filename order, and
recorded in the schema_migrations table with its SHA-256 checksum. SQL is split
on semicolons while respecting CREATE TRIGGER ... BEGIN ... END blocks.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sqlalchemy import text

MIGRATIONS_DIR = Path(__file__).resolve().parent / "versions"


def split_sql_statements(sql: str) -> list[str]:
    """Split SQL into individual statements without breaking trigger bodies."""
    statements: list[str] = []
    buffer: list[str] = []
    in_trigger = False
    in_string = False
    for line in sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        upper = stripped.upper()
        if upper.startswith("CREATE TRIGGER"):
            in_trigger = True
        buffer.append(line)
        # A trigger body ends with a line containing END; (optionally followed by nothing).
        if in_trigger and re.search(r"\bEND\s*;?\s*$", upper):
            statements.append("\n".join(buffer).strip())
            buffer = []
            in_trigger = False
            continue
        if not in_trigger:
            joined = "\n".join(buffer)
            # Track single-quoted strings when checking for statement terminators.
            for ch in joined:
                if ch == "'":
                    in_string = not in_string
            if joined.rstrip().endswith(";") and not in_string:
                statements.append(joined.strip())
                buffer = []
                in_string = False
    if buffer:
        remainder = "\n".join(buffer).strip()
        if remainder:
            statements.append(remainder)
    return [s for s in statements if s and s != ";"]


def applied_versions(connection) -> dict[str, str]:
    connection.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL, checksum TEXT NOT NULL)"
        )
    )
    rows = connection.execute(text("SELECT version, checksum FROM schema_migrations")).fetchall()
    return {row[0]: row[1] for row in rows}


def pending_files(connection) -> list[Path]:
    applied = applied_versions(connection)
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    return [f for f in files if f.name not in applied]


def upgrade(connection) -> list[str]:
    """Apply all pending migrations. Caller owns the transaction/commit."""
    applied_now: list[str] = []
    for path in pending_files(connection):
        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        for statement in split_sql_statements(sql):
            if statement:
                connection.execute(text(statement))
        connection.execute(
            text("INSERT INTO schema_migrations (version, applied_at, checksum) VALUES (:v, :t, :c)"),
            {"v": path.name, "t": _now_iso(), "c": checksum},
        )
        applied_now.append(path.name)
    return applied_now


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
