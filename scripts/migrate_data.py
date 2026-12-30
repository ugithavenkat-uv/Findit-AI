"""Safe local -> production data migration for SQLite + uploads (no automatic sync).

Usage (Windows):
    python scripts\\migrate_data.py export --db instance\\findit.db --uploads uploads --out findit_export
    # Copy findit_export to the Render persistent disk (/data) using Render Shell, then:
    python scripts\\migrate_data.py import --archive findit_export\\<timestamp> --db /data/findit.db --uploads /data/uploads --yes

The import refuses to overwrite a database that already contains reports unless
--replace is explicitly supplied (destructive; take a backup first).
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def export_data(db_path: Path, uploads_path: Path, out_dir: Path) -> Path:
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target = out_dir / stamp
    (target / "uploads").mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target / "findit.db"))
    try:
        src.backup(dst)  # Consistent online backup even if the app is running.
    finally:
        dst.close()
        src.close()
    if uploads_path.exists():
        shutil.copytree(uploads_path, target / "uploads", dirs_exist_ok=True)
    return target


def import_data(archive: Path, db_path: Path, uploads_path: Path, *, replace: bool) -> None:
    archive_db = archive / "findit.db"
    if not archive_db.is_file():
        raise SystemExit(f"Archive database not found: {archive_db}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    uploads_path.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        try:
            existing = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='reports'").fetchone()[0]
            count = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] if existing else 0
        finally:
            conn.close()
        if count > 0 and not replace:
            raise SystemExit(
                f"Target database already has {count} reports. Back it up first, then re-run with --replace to overwrite."
            )
    shutil.copy2(archive_db, db_path)
    archive_uploads = archive / "uploads"
    if archive_uploads.exists():
        shutil.copytree(archive_uploads, uploads_path, dirs_exist_ok=True)
    print(f"Imported database to {db_path} and uploads to {uploads_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export/import FindIt AI SQLite data and images.")
    sub = parser.add_subparsers(dest="action", required=True)

    exp = sub.add_parser("export")
    exp.add_argument("--db", type=Path, default=Path("instance/findit.db"))
    exp.add_argument("--uploads", type=Path, default=Path("uploads"))
    exp.add_argument("--out", type=Path, default=Path("findit_export"))

    imp = sub.add_parser("import")
    imp.add_argument("--archive", type=Path, required=True)
    imp.add_argument("--db", type=Path, required=True)
    imp.add_argument("--uploads", type=Path, required=True)
    imp.add_argument("--yes", action="store_true", help="Confirm import")
    imp.add_argument("--replace", action="store_true", help="Overwrite a target database that already has reports")

    args = parser.parse_args()
    if args.action == "export":
        print("Exported to:", export_data(args.db, args.uploads, args.out))
    else:
        if not args.yes:
            raise SystemExit("Pass --yes to confirm the import.")
        import_data(args.archive, args.db, args.uploads, replace=args.replace)


if __name__ == "__main__":
    main()
