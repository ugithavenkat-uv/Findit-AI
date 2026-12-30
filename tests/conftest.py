"""Shared pytest fixtures for FindIt AI."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from app import create_app
from app.extensions import db
from app.models import Category, Location, User
from config import TestingConfig


@pytest.fixture()
def app(tmp_path):
    config = TestingConfig()
    config.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'test.db'}"
    config.UPLOAD_ROOT = tmp_path / "uploads"
    config.PUBLIC_UPLOAD_DIR = config.UPLOAD_ROOT / "public"
    config.PRIVATE_UPLOAD_DIR = config.UPLOAD_ROOT / "private"
    config.TEMP_UPLOAD_DIR = config.UPLOAD_ROOT / "tmp"
    config.BACKUP_DIR = tmp_path / "backups"
    config.WTF_CSRF_ENABLED = False
    config.LOAD_AI_MODELS = False
    application = create_app(config)
    with application.app_context():
        db.create_all()
        for name in config.INITIAL_CATEGORIES:
            db.session.add(Category(name=name))
        for name in config.INITIAL_LOCATIONS:
            db.session.add(Location(name=name))
        db.session.commit()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def make_user(app, email: str, role: str = "student", password: str = "TestPass12345!") -> User:
    from app.auth.service import hash_password

    user = User(
        name=email.split("@")[0].title(),
        email=email,
        student_id=email.split("@")[0].upper() if role == "student" else None,
        department="Computer Science",
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


def login(client, email: str, password: str = "TestPass12345!", admin: bool = False):
    path = "/admin/login" if admin else "/login"
    return client.post(path, data={"email": email, "password": password}, follow_redirects=True)


def fake_image(color=(40, 80, 200), filename="item.jpg", fmt="JPEG") -> FileStorage:
    img = Image.new("RGB", (120, 90), color)
    buf = BytesIO()
    img.save(buf, format=fmt)
    buf.seek(0)
    return FileStorage(stream=buf, filename=filename, content_type="image/jpeg")
