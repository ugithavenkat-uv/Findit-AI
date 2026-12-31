"""FindIt AI application factory.

AI models are loaded exactly once per server process inside create_app()
and shared through app.extensions['ai_engine'].
"""

from __future__ import annotations

import base64
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request, session
from sqlalchemy import event, text

from config import Config, DevelopmentConfig, ProductionConfig
from app.extensions import csrf, db, login_manager, mail

logger = logging.getLogger(__name__)


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    """SQLite disables foreign key enforcement by default; turn it on per connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    try:
        cursor.execute("PRAGMA journal_mode=WAL")  # Safer concurrent reads/writes with threaded WSGI
    except Exception:
        pass
    cursor.close()


def _select_config():
    """Select environment configuration; explicit config_object always takes precedence."""
    name = os.environ.get("FLASK_CONFIG", "development").strip().lower()
    return {"production": ProductionConfig, "development": DevelopmentConfig}.get(name, Config)


def _initialize_runtime_database(app: Flask) -> None:
    """Apply pending migrations and seed lookups on a persistent production disk."""
    try:
        from migrations.manager import upgrade
        from app.models import Category, Location

        with app.app_context():
            with db.engine.begin() as connection:
                applied = upgrade(connection)
            if applied:
                logger.info("Applied production migrations: %s", ", ".join(applied))
            added = 0
            for name in app.config["INITIAL_CATEGORIES"]:
                if not Category.query.filter_by(name=name).first():
                    db.session.add(Category(name=name, is_active=True))
                    added += 1
            for name in app.config["INITIAL_LOCATIONS"]:
                if not Location.query.filter_by(name=name).first():
                    db.session.add(Location(name=name, is_active=True))
                    added += 1
            if added:
                db.session.commit()
                logger.info("Seeded %s default lookup records", added)
    except Exception as exc:
        logger.error("Production database initialisation failed: %s", exc)


def create_app(config_object=None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object or _select_config())
    app.config["FLASK_CONFIG"] = os.environ.get("FLASK_CONFIG", "development").strip().lower()

    # Ensure runtime directories exist on Windows and Linux.
    # fail fast rather than silently falling back to ephemeral storage (SRS §8.4).
    for key in ("UPLOAD_ROOT", "PUBLIC_UPLOAD_DIR", "PRIVATE_UPLOAD_DIR", "TEMP_UPLOAD_DIR", "BACKUP_DIR"):
        target = Path(app.config[key])
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"Configured storage path '{target}' is not writable ({exc}). "
                "On Render, upgrade to a paid plan, attach a Persistent Disk at mount path /data, "
                "and verify UPLOAD_ROOT=/data/uploads."
            ) from exc
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)
    login_manager.init_app(app)
    with app.app_context():
        event.listen(db.engine, "connect", _enable_sqlite_foreign_keys)

    # Load MobileNetV2 + Sentence Transformers once at startup. Failures are
    # recorded, never fatal: reports are still saved and AI processing is retried.
    from app.ai.engine import AIEngine

    engine = AIEngine(app.config)
    if app.config.get("LOAD_AI_MODELS", True):
        engine.load()
    app.extensions["ai_engine"] = engine

    from app.models import User  # noqa: F401 - registers Flask-Login user loader target

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.unauthorized_handler
    def unauthorized():
        from flask import redirect, url_for
        from flask_login import current_user

        if current_user.is_authenticated:
            return render_template("errors/403.html"), 403
        target = "admin.login" if request.path.startswith("/admin") else "auth.login"
        return redirect(url_for(target, next=request.path))

    # Register blueprints (thin routes; logic lives in module service.py files).
    from app.auth.routes import bp as auth_bp
    from app.reports.routes import bp as reports_bp
    from app.matching.routes import bp as matching_bp
    from app.claims.routes import bp as claims_bp
    from app.admin.routes import bp as admin_bp
    from app.notifications.routes import bp as notifications_bp
    from app.chatbot.routes import bp as chatbot_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(matching_bp)
    app.register_blueprint(claims_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(chatbot_bp)

    from app.cli import register_commands

    register_commands(app)

    @app.template_filter("b64encode")
    def b64encode_filter(data: bytes) -> str:
        return base64.b64encode(data).decode("ascii")

    # On managed hosts (Render), apply version-controlled migrations to the
    # persistent disk on startup. This only creates missing tables/lookups;
    # it never deletes or resets existing records.
    if app.config.get("FLASK_CONFIG") == "production" or os.environ.get("AUTO_MIGRATE") == "1":
        _initialize_runtime_database(app)

    @app.get("/health")
    def health_check():
        """Lightweight liveness/readiness endpoint for Render and load balancers."""
        db_ok = True
        try:
            with db.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        engine = app.extensions["ai_engine"]
        return (
            jsonify(
                {
                    "status": "ok" if db_ok else "degraded",
                    "database": "connected" if db_ok else "unavailable",
                    "ai_ready": engine.matching_ready,
                }
            ),
            200 if db_ok else 503,
        )

    @app.context_processor
    def inject_globals():
        from flask_login import current_user
        from app.models import Category, Location, Notification

        categories, locations = [], []
        unread_count = 0
        try:
            categories = Category.query.filter_by(is_active=True).order_by(Category.name).all()
            locations = Location.query.filter_by(is_active=True).order_by(Location.name).all()
            if current_user.is_authenticated:
                unread_count = Notification.query.filter_by(
                    user_id=current_user.id, is_read=False
                ).count()
        except Exception as exc:  # Tables may not exist yet during initial migration.
            logger.debug("Context lookup skipped: %s", exc)

        return {
            "categories": categories,
            "locations": locations,
            "unread_notifications": unread_count,
            "current_year": datetime.now(timezone.utc).year,
            "ai_available": app.extensions["ai_engine"].matching_ready,
        }

    @app.before_request
    def enforce_session_timeout():
        """Expire idle sessions after SESSION_TIMEOUT_MINUTES (NFR-10)."""
        from flask_login import current_user

        if not current_user.is_authenticated:
            session.pop("last_activity", None)
            return
        last = session.get("last_activity")
        now = datetime.now(timezone.utc).timestamp()
        if last and (now - last) > app.config["SESSION_TIMEOUT_MINUTES"] * 60:
            from flask_login import logout_user

            logout_user()
            session.clear()
            from flask import flash, redirect, url_for

            flash("Your session expired due to inactivity. Please sign in again.", "info")
            return redirect(url_for("auth.login"))
        session["last_activity"] = now
        session.permanent = True

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        return response

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def request_too_large(_error):
        return render_template("errors/413.html"), 413

    @app.errorhandler(500)
    def server_error(error):
        # Never display a traceback to users (NFR-26); log only safe details.
        logger.error("Unhandled error at %s: %s", request.path, getattr(error, "name", "error"))
        db.session.rollback()
        return render_template("errors/500.html"), 500

    return app
