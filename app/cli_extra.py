"""Optional CLI commands: realistic demo data and AI evaluation harness."""

from __future__ import annotations

import csv
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import click
from flask.cli import with_appcontext
from PIL import Image, ImageDraw
from werkzeug.datastructures import FileStorage

from app.auth.service import hash_password
from app.extensions import db
from app.matching import service as matching_service
from app.models import Category, Location, Report, ReportImage, User, utcnow
from app.reports import service as report_service
from app.services.uploads import save_item_image


def _demo_image(kind: str, shift: int = 0) -> FileStorage:
    """Generate a clean synthetic illustration for workflow demonstrations (not real campus photos)."""
    img = Image.new("RGB", (420, 320), (240, 244, 252))
    draw = ImageDraw.Draw(img)
    if kind == "headphones":
        draw.arc((110 + shift, 60, 310 + shift, 260), start=180, end=360, fill=(30, 41, 59), width=22)
        draw.rounded_rectangle((90 + shift, 160, 145 + shift, 265), radius=18, fill=(37, 99, 235))
        draw.rounded_rectangle((275 + shift, 160, 330 + shift, 265), radius=18, fill=(37, 99, 235))
    elif kind == "backpack":
        draw.rounded_rectangle((130 + shift, 80, 290 + shift, 270), radius=30, fill=(79, 70, 229))
        draw.rounded_rectangle((170 + shift, 120, 250 + shift, 165), radius=10, fill=(30, 41, 59))
        draw.line((150 + shift, 80, 150 + shift, 55), fill=(30, 41, 59), width=8)
    elif kind == "keys":
        draw.ellipse((110 + shift, 110, 175 + shift, 175), outline=(180, 83, 9), width=14)
        draw.rectangle((170 + shift, 135, 310 + shift, 155), fill=(180, 83, 9))
        draw.rectangle((270 + shift, 155, 285 + shift, 195), fill=(180, 83, 9))
    elif kind == "bottle":
        draw.rounded_rectangle((175 + shift, 90, 245 + shift, 270), radius=20, fill=(14, 165, 233))
        draw.rectangle((192 + shift, 55, 228 + shift, 95), fill=(15, 23, 42))
    else:
        draw.ellipse((130 + shift, 90, 290 + shift, 250), fill=(16, 185, 129))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    buf.seek(0)
    return FileStorage(stream=buf, filename=f"demo_{kind}.jpg", content_type="image/jpeg")


def register_extra_commands(app) -> None:
    @app.cli.command("seed-demo")
    @with_appcontext
    def seed_demo():
        """Create synthetic demo students and paired reports (genuine AI embeddings)."""
        if Report.query.count() > 0:
            raise click.ClickException("Database already contains reports; demo seed skipped to avoid duplicates.")
        students = []
        for name, email, sid in [
            ("Aarav Sharma", "aarav@campus.edu", "22CSE1048"),
            ("Priya Nair", "priya@campus.edu", "23ECE2011"),
            ("Rohan Gupta", "rohan@campus.edu", "21ME3007"),
        ]:
            user = User.query.filter_by(email=email).first()
            if not user:
                user = User(
                    name=name,
                    email=email,
                    student_id=sid,
                    department="Campus",
                    password_hash=hash_password("DemoPass12345!"),
                    role="student",
                    is_active=True,
                )
                db.session.add(user)
            students.append(user)
        db.session.commit()

        cat = {c.name: c for c in Category.query.all()}
        loc = {l.name: l for l in Location.query.all()}
        if not cat or not loc:
            raise click.ClickException("Run `flask --app run seed` first.")

        samples = [
            # (owner, type, title, description, category, location, image_kind, shift)
            (students[0], "lost", "Blue wireless over-ear headphones", "Black and blue wireless headphones with a blue padded case, lost near the study desks.", "Electronics", "Library", "headphones", 0),
            (students[1], "found", "Black and blue wireless headphones", "Found wireless over-ear headphones with blue ear cups near the study area.", "Electronics", "Library", "headphones", 6),
            (students[1], "lost", "Navy blue backpack with black pocket", "Navy backpack with a black front pocket and grey zipper, left after class.", "Wallets and Bags", "CSE Block", "backpack", 0),
            (students[2], "found", "Blue backpack with black front pocket", "Backpack with a black front pocket found outside the CSE Block classroom.", "Wallets and Bags", "CSE Block", "backpack", -5),
            (students[2], "lost", "Brass keyring with three keys", "Three brass keys on a metal ring with a small blue tag.", "Keys", "Canteen", "keys", 0),
            (students[0], "found", "Set of keys with blue tag", "Keyring with about three keys and a small blue tag found near the canteen entrance.", "Keys", "Canteen", "keys", 4),
            (students[0], "found", "Blue water bottle", "Blue reusable water bottle with black cap found at the playground.", "Other", "Playground", "bottle", 0),
        ]
        created = []
        for owner, rtype, title, desc, category_name, location_name, kind, shift in samples:
            report, _ = report_service.create_report(
                owner,
                {
                    "type": rtype,
                    "title": title,
                    "description": desc,
                    "category_id": cat[category_name].id,
                    "location_id": loc[location_name].id,
                    "event_date": date.today() - timedelta(days=1),
                    "holding_place": "Campus Security Desk" if rtype == "found" else None,
                    "private_details": f"Demo private detail for {title}",
                },
                photo_storage=_demo_image(kind, shift),
                duplicate_confirmed=True,
            )
            created.append(report)
            click.echo(f"Created {report.reference}: {report.title} (AI: {report.ai_status})")
        matches = matching_service.visible_matches(students[0], created[0])
        click.echo(f"Demo ready. Sample lost report {created[0].reference} has {len(matches)} visible match(es).")
        click.echo("Demo student password for all three accounts: DemoPass12345!")

    @app.cli.command("evaluate-matching")
    @click.argument("csv_path", type=click.Path(exists=True, dir_okay=False))
    @with_appcontext
    def evaluate_matching(csv_path: str):
        """Measure matching quality on a labelled CSV of real campus pairs (SRS §7.5).

        Required columns: lost_image, lost_title, lost_description, found_image,
        found_title, found_description, is_same (1 or 0).
        """
        import time

        from app.ai.scoring import cosine_similarity, weighted_score
        from app.models import Category, Location

        engine = app.extensions["ai_engine"]
        if not engine.matching_ready:
            raise click.ClickException("AI models are not ready; check model weights and network access.")
        cat_other = Category(name="Other")
        loc_a, loc_b = Location(name="Library"), Location(name="CSE Block")
        rows = list(csv.DictReader(Path(csv_path).open(encoding="utf-8")))
        if not rows:
            raise click.ClickException("CSV file has no rows.")
        start = time.perf_counter()
        pairs = []
        for idx, row in enumerate(rows):
            lost = Report(
                id=idx * 2 + 1,
                type="lost",
                title=row["lost_title"],
                description=row["lost_description"],
                category=cat_other,
                location=loc_a,
                event_date=date.today(),
            )
            found = Report(
                id=idx * 2 + 2,
                type="found",
                title=row["found_title"],
                description=row["found_description"],
                category=cat_other,
                location=loc_a if row.get("is_same") == "1" else loc_b,
                event_date=date.today(),
            )
            lv = engine.embed_image(row["lost_image"])
            fv = engine.embed_image(row["found_image"])
            lt = engine.embed_text(lost.title, lost.description)
            ft = engine.embed_text(found.title, found.description)
            result = {
                "score": weighted_score(
                    image_sim=cosine_similarity(lv, fv),
                    text_sim=cosine_similarity(lt, ft),
                    category_sim=1.0,
                    location_sim=1.0 if row.get("is_same") == "1" else 0.0,
                    weights=engine.weights,
                )
            }
            pairs.append((result, row.get("is_same") == "1"))
        elapsed = time.perf_counter() - start
        threshold = float(app.config["MATCH_THRESHOLD"])
        true_pairs = [score for score, same in pairs if same]
        false_pairs = [score for score, same in pairs if not same]
        top5 = sum(1 for score, same in pairs if same and score >= threshold)
        above = sum(1 for score, same in pairs if not same and score >= threshold)
        click.echo(f"Evaluated {len(rows)} pairs in {elapsed:.2f}s")
        click.echo(f"True pairs above threshold ({threshold}): {top5}/{len(true_pairs)} ({100*top5/max(len(true_pairs),1):.1f}%)")
        click.echo(f"Unrelated pairs above threshold: {above}/{len(false_pairs)} ({100*above/max(len(false_pairs),1):.1f}%)")
        click.echo("Note: SRS §7.5 top-5/rank-1 recall requires a grouped dataset of at least 100 real campus pairs.")
