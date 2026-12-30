"""Reporting, upload validation, privacy and search tests (FR-10..24, TC-03..06)."""

from datetime import date

from app.extensions import db
from app.models import Category, Location, Report
from app.services.uploads import UploadValidationError, save_item_image
from tests.conftest import fake_image, login, make_user


def _report_data(app, rtype="lost", **overrides):
    cat = Category.query.first()
    loc = Location.query.first()
    data = {
        "title": "Black wireless headphones",
        "category_id": cat.id,
        "location_id": loc.id,
        "description": "Over-ear wireless headphones with a black case",
        "event_date": date.today().isoformat(),
        "private_details": "SECRET_SERIAL_98765",
        "form_token": "token-" + "a" * 30,
    }
    if rtype == "found":
        data["holding_place"] = "Library Desk"
    data.update(overrides)
    return data


def test_valid_lost_report_and_reference(client, app):
    user = make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    resp = client.post(
        "/reports/lost/new",
        data=_report_data(app),
        follow_redirects=True,
    )
    assert resp.status_code == 200
    report = Report.query.filter_by(user_id=user.id).first()
    assert report is not None
    assert report.reference.startswith("L-")
    assert report.reference.encode() in resp.data
    assert report.status == "Lost"


def test_disguised_non_image_rejected(client, app):
    make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    from io import BytesIO
    from werkzeug.datastructures import FileStorage

    fake = FileStorage(stream=BytesIO(b"not an image at all"), filename="photo.jpg", content_type="image/jpeg")
    with app.app_context():
        try:
            save_item_image(fake)
            assert False, "Disguised non-image should be rejected"
        except UploadValidationError:
            pass
    resp = client.post(
        "/reports/found/new",
        data={**_report_data(app, "found"), "photo": fake},
        follow_redirects=True,
    )
    assert Report.query.count() == 0
    assert b"not a valid image" in resp.data.lower() or b"photo" in resp.data.lower()


def test_double_submission_prevented(client, app):
    make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    data = _report_data(app)
    client.post("/reports/lost/new", data=data)
    second = client.post("/reports/lost/new", data=data)
    assert Report.query.count() == 1
    assert second.status_code in (400, 302, 200)


def test_private_details_never_public(client, app):
    owner = make_user(app, "owner@campus.edu")
    other = make_user(app, "other@campus.edu")
    login(client, "owner@campus.edu")
    client.post("/reports/lost/new", data=_report_data(app), follow_redirects=True)
    report = Report.query.first()
    client.post("/logout")
    login(client, "other@campus.edu")
    resp = client.get(f"/items/{report.id}")
    assert resp.status_code == 200
    assert b"SECRET_SERIAL_98765" not in resp.data
    client.post("/logout")
    login(client, "owner@campus.edu")
    assert b"SECRET_SERIAL_98765" in client.get(f"/items/{report.id}").data


def test_sensitive_category_hides_public_photo(client, app):
    make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    sensitive = Category.query.filter_by(name="ID and Documents").first()
    resp = client.post(
        "/reports/found/new",
        data={**_report_data(app, "found", category_id=sensitive.id), "photo": fake_image()},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    report = Report.query.first()
    assert report.photo_hidden is True
    assert report.public_image is None
    assert b"Photo hidden for privacy" in resp.data or b"hidden publicly" in resp.data


def test_search_combined_filters_and_pagination(client, app):
    make_user(app, "owner@campus.edu")
    login(client, "owner@campus.edu")
    cat = Category.query.first()
    loc = Location.query.first()
    for i in range(3):
        client.post(
            "/reports/lost/new",
            data=_report_data(app, title=f"Blue notebook {i}", category_id=cat.id, location_id=loc.id),
        )
    client.post("/reports/found/new", data={**_report_data(app, "found", title="Red umbrella", category_id=cat.id, location_id=loc.id), "photo": fake_image()}, content_type="multipart/form-data")
    resp = client.get("/items?q=Blue&type=lost")
    assert resp.status_code == 200
    assert b"Blue notebook" in resp.data
    assert b"Red umbrella" not in resp.data
    resp = client.get("/items?sort=oldest&per_page=2")
    assert resp.status_code == 200
