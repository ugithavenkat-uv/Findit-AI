"""Browse Items regression tests and local/production deployment configuration checks."""

from datetime import date, timedelta
from io import BytesIO

from PIL import Image
from werkzeug.datastructures import FileStorage

from app.extensions import db
from app.models import Category, Location, Report, utcnow
from tests.conftest import login, make_user


def _image():
    buf = BytesIO()
    Image.new("RGB", (80, 60), (30, 90, 200)).save(buf, format="JPEG")
    buf.seek(0)
    return FileStorage(stream=buf, filename="photo.jpg", content_type="image/jpeg")


def test_browse_items_found_images_filters_pagination_and_details(client, app):
    user = make_user(app, "browse@campus.edu")
    cat = Category.query.first()
    loc = Location.query.first()
    for i in range(4):
        r = Report(
            reference=f"F-BROWSE-{i}",
            user_id=user.id,
            type="found",
            status="Found",
            title=f"Blue backpack {i}",
            description="Found a blue backpack near the library",
            category_id=cat.id,
            location_id=loc.id,
            event_date=date.today() - timedelta(days=i),
            holding_place="Campus Security Desk",
            expires_at=utcnow() + timedelta(days=60),
            ai_status="ready",
        )
        db.session.add(r)
        db.session.flush()
        from app.services.uploads import save_item_image

        _image().stream.seek(0)
        stored = save_item_image(_image())
        from app.models import ReportImage

        db.session.add(
            ReportImage(
                report_id=r.id,
                file_path=stored.relative_path,
                original_name=stored.original_name,
                mime_type=stored.mime_type,
                is_public=True,
            )
        )
    db.session.commit()

    login(client, "browse@campus.edu")
    resp = client.get("/items")
    assert resp.status_code == 200
    assert b"item-card" in resp.data
    assert b"Blue backpack 0" in resp.data
    # Found item photos are served through the authorised route.
    first = Report.query.filter_by(reference="F-BROWSE-0").first()
    photo = client.get(f"/reports/{first.id}/photo")
    assert photo.status_code == 200 and photo.mimetype == "image/jpeg"

    # Combined search + type + category + location + date + pagination.
    resp = client.get(
        "/items?q=backpack&type=found&category_id="
        f"{cat.id}&location_id={loc.id}&date_from={(date.today()-timedelta(days=3)).isoformat()}&sort=oldest&page=1"
    )
    assert resp.status_code == 200
    assert b"Blue backpack 3" in resp.data
    assert client.get(f"/items/{first.id}").status_code == 200


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["status"] == "ok"
    assert payload["database"] == "connected"


def test_production_config_enforces_secure_secrets(monkeypatch):
    import importlib
    import config as cfg

    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    try:
        importlib.reload(cfg)
        assert False, "ProductionConfig must require SECRET_KEY"
    except RuntimeError:
        pass
    monkeypatch.setenv("SECRET_KEY", "unit-test-secret-value")
    monkeypatch.setenv("FLASK_CONFIG", "production")
    importlib.reload(cfg)
    assert cfg.ProductionConfig.SESSION_COOKIE_SECURE is True
    assert cfg.ProductionConfig.DEBUG is False
    monkeypatch.setenv("PORT", "8765")
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("findit_gunicorn_conf", Path("gunicorn.conf.py"))
    gconf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gconf)
    assert gconf.bind == "0.0.0.0:8765"
    assert gconf.workers == 1
