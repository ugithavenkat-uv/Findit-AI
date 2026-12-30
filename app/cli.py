"""Flask CLI commands for administration, migrations and scheduled tasks."""

from __future__ import annotations

import click
from flask.cli import with_appcontext
from werkzeug.security import generate_password_hash

from app.extensions import db
from app.models import Category, Location, User, utcnow


def register_commands(app) -> None:
    @app.cli.command("db-upgrade")
    @with_appcontext
    def db_upgrade():
        """Apply pending version-controlled SQLite migrations."""
        from migrations.manager import upgrade

        with db.engine.begin() as connection:
            applied = upgrade(connection)
        if applied:
            click.echo("Applied migrations: " + ", ".join(applied))
        else:
            click.echo("Database is already up to date.")

    @app.cli.command("db-status")
    @with_appcontext
    def db_status():
        """Show applied and pending migration files."""
        from migrations.manager import applied_versions, pending_files

        with db.engine.connect() as connection:
            applied = applied_versions(connection)
            pending = [p.name for p in pending_files(connection)]
        click.echo(f"Applied ({len(applied)}): " + (", ".join(sorted(applied)) or "none"))
        click.echo(f"Pending ({len(pending)}): " + (", ".join(pending) or "none"))

    @app.cli.command("seed")
    @with_appcontext
    def seed():
        """Insert the SRS default categories and campus locations (idempotent)."""
        added = 0
        for name in app.config["INITIAL_CATEGORIES"]:
            if not Category.query.filter_by(name=name).first():
                db.session.add(Category(name=name, is_active=True))
                added += 1
        for name in app.config["INITIAL_LOCATIONS"]:
            if not Location.query.filter_by(name=name).first():
                db.session.add(Location(name=name, is_active=True))
                added += 1
        db.session.commit()
        click.echo(f"Seed complete: {added} new lookup records added.")

    @app.cli.command("create-admin")
    @click.option("--name", envvar="ADMIN_NAME", prompt=True)
    @click.option("--email", envvar="ADMIN_EMAIL", prompt=True)
    @click.option("--password", envvar="ADMIN_PASSWORD", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--department", envvar="ADMIN_DEPARTMENT", default="Campus Security", show_default=True)
    @with_appcontext
    def create_admin(name, email, password, department):
        """Create an administrator account (never possible through public registration)."""
        email = email.strip().lower()
        if len(password) < 10:
            raise click.ClickException("Admin password must be at least 10 characters.")
        if User.query.filter_by(email=email).first():
            raise click.ClickException("An account with this email already exists.")
        admin = User(
            name=name.strip(),
            email=email,
            student_id=None,
            department=department.strip(),
            password_hash=generate_password_hash(password, method="scrypt"),
            role="admin",
            is_active=True,
        )
        db.session.add(admin)
        db.session.commit()
        click.echo(f"Administrator created: {admin.email}")

    @app.cli.command("tasks")
    @click.option("--job", type=click.Choice(["all", "reminders", "retry-ai", "archive", "backup"]), default="all")
    @with_appcontext
    def run_tasks(job):
        """Run expiry reminders, failed-AI retries, archiving and backup."""
        from app.services.task_service import run_scheduled_tasks

        summary = run_scheduled_tasks(job)
        for key, value in summary.items():
            click.echo(f"{key}: {value}")

    # Additional commands (demo data, evaluation harness) are registered below
    # when their service modules are imported.
    try:
        from app.cli_extra import register_extra_commands

        register_extra_commands(app)
    except ImportError:
        pass
