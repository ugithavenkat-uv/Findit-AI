"""Authentication, role separation and password security tests (FR-01..09, TC-01/02)."""

from app.extensions import db
from app.models import User
from tests.conftest import login, make_user


def test_duplicate_email_rejected(client, app):
    make_user(app, "aarav@campus.edu")
    resp = client.post(
        "/register",
        data={
            "name": "Aarav Sharma",
            "email": "aarav@campus.edu",
            "student_id": "22CSE9999",
            "department": "CSE",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
            "agree_privacy": "y",
        },
    )
    assert resp.status_code == 400
    assert b"already registered" in resp.data.lower()
    assert User.query.filter_by(email="aarav@campus.edu").count() == 1


def test_registration_forces_student_role(client, app):
    resp = client.post(
        "/register",
        data={
            "name": "Sneaky Admin",
            "email": "sneaky@campus.edu",
            "student_id": "22CSE1111",
            "department": "CSE",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
            "agree_privacy": "y",
            "role": "admin",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    user = User.query.filter_by(email="sneaky@campus.edu").first()
    assert user is not None and user.role == "student"
    assert user.password_hash != "StrongPass123!" and user.password_hash.startswith("scrypt:")


def test_student_denied_admin_pages(client, app):
    make_user(app, "student@campus.edu")
    login(client, "student@campus.edu")
    for path in ("/admin/", "/admin/students", "/admin/claims", "/admin/analytics"):
        assert client.get(path).status_code == 403, path


def test_separate_admin_login(client, app):
    make_user(app, "admin@campus.edu", role="admin")
    make_user(app, "student@campus.edu")
    # Admin cannot sign in through the student portal
    resp = login(client, "admin@campus.edu", admin=False)
    assert b"Invalid email or password" in resp.data
    # Student cannot sign in through the admin portal
    resp = login(client, "student@campus.edu", admin=True)
    assert b"Invalid email or password" in resp.data
    # Admin signs in through the admin portal
    resp = login(client, "admin@campus.edu", admin=True)
    assert resp.status_code == 200
    assert client.get("/admin/").status_code == 200


def test_deactivated_account_cannot_login(client, app):
    user = make_user(app, "inactive@campus.edu")
    user.is_active = False
    db.session.commit()
    resp = login(client, "inactive@campus.edu")
    assert b"Invalid email or password" in resp.data


def test_login_lockout_after_repeated_failures(client, app):
    make_user(app, "lock@campus.edu")
    for _ in range(app.config["MAX_FAILED_LOGINS"]):
        client.post("/login", data={"email": "lock@campus.edu", "password": "wrong-password"})
    user = User.query.filter_by(email="lock@campus.edu").first()
    assert user.locked_until is not None
    resp = login(client, "lock@campus.edu", "TestPass12345!")
    assert b"Too many failed attempts" in resp.data
