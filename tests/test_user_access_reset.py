"""Access code reset: an admin makes a one-time link, the person opens it and
gets a new access code. Runs against the file fallback with no real database
and no real email."""

from datetime import datetime, timedelta, timezone

import sys

import pytest


@pytest.fixture()
def app_module(flask_app):
    """app.py, loaded by the shared fixture with its mocks in place. Importing
    it at the top of this file would load it before them."""
    return sys.modules["app"]


@pytest.fixture()
def users(monkeypatch, app_module):
    store = [
        {"email": "admin@example.com", "name": "Admin", "role": "admin", "access_code": "admin-code"},
        {"email": "Sam@Example.com", "name": "Sam", "role": "user", "access_code": "old-code"},
    ]
    monkeypatch.setattr(app_module, "get_user_db", lambda: None)
    monkeypatch.setattr(app_module, "load_users", lambda: store)
    monkeypatch.setattr(app_module, "save_users", lambda new: None)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    app_module._access_resets.clear()
    app_module._active_sessions.clear()
    return store


def _sign_in(client, role="admin", email="admin@example.com"):
    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user_email"] = email
        sess["user_role"] = role


def _token(reset_url: str) -> str:
    return reset_url.rsplit("/", 1)[1]


def test_reset_needs_an_admin(client, users):
    assert client.post("/api/admin/users/sam@example.com/reset-access").status_code == 401
    _sign_in(client, role="user", email="sam@example.com")
    assert client.post("/api/admin/users/sam@example.com/reset-access").status_code == 403


def test_unknown_user_is_not_found(client, users):
    _sign_in(client)
    assert client.post("/api/admin/users/nobody@example.com/reset-access").status_code == 404


def test_without_resend_the_admin_gets_the_link_and_it_works_once(client, users, app_module):
    _sign_in(client)
    data = client.post("/api/admin/users/sam@example.com/reset-access").get_json()
    assert data["success"] and data["emailed"] is False
    assert "/reset-access/" in data["reset_url"]
    token = _token(data["reset_url"])
    # Only the hash of the link is kept
    assert token not in app_module._access_resets

    with client.session_transaction() as sess:
        sess.clear()  # the person using the link is not signed in

    # Looking at the link changes nothing
    assert client.get(f"/api/auth/reset/{token}").get_json() == {"valid": True, "email": "Sam@Example.com", "name": "Sam"}
    assert users[1]["access_code"] == "old-code"

    app_module._active_sessions["sam@example.com"] = "some-session"
    done = client.post(f"/api/auth/reset/{token}").get_json()
    assert done["success"] and done["access_code"] not in ("", "old-code")
    assert users[1]["access_code"] == done["access_code"]
    assert "sam@example.com" not in app_module._active_sessions  # signed out everywhere

    # The link is used up
    assert client.get(f"/api/auth/reset/{token}").status_code == 404
    assert client.post(f"/api/auth/reset/{token}").status_code == 404


def test_a_new_link_replaces_the_old_one(client, users):
    _sign_in(client)
    first = _token(client.post("/api/admin/users/sam@example.com/reset-access").get_json()["reset_url"])
    second = _token(client.post("/api/admin/users/sam@example.com/reset-access").get_json()["reset_url"])
    assert client.get(f"/api/auth/reset/{first}").status_code == 404
    assert client.get(f"/api/auth/reset/{second}").status_code == 200


def test_expired_and_made_up_links_are_refused(client, users, app_module):
    assert client.get("/api/auth/reset/not-a-real-link").status_code == 404
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    app_module._access_resets[app_module._hash_reset_token("old")] = {"email": "sam@example.com", "expires": past}
    assert client.post("/api/auth/reset/old").status_code == 404
    assert users[1]["access_code"] == "old-code"


def test_with_resend_the_link_is_emailed_and_not_returned(client, users, monkeypatch, app_module):
    sent = {}

    class Reply:
        status_code = 200
        text = "{}"

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.update(url=url, headers=headers, json=json)
        return Reply()

    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setattr(app_module.requests, "post", fake_post)
    _sign_in(client)
    data = client.post(
        "/api/admin/users/sam@example.com/reset-access", headers={"X-Forwarded-Proto": "https"}
    ).get_json()
    assert data["emailed"] is True and "reset_url" not in data
    assert sent["url"] == "https://api.resend.com/emails"
    assert sent["headers"]["Authorization"] == "Bearer re_test"
    assert sent["json"]["to"] == ["Sam@Example.com"]
    assert "https://localhost/reset-access/" in sent["json"]["text"]


def test_user_list_hides_private_fields(client, users):
    users[1]["access_reset_hash"] = "abc"
    users[1]["active_session_id"] = "xyz"
    _sign_in(client)
    listed = client.get("/api/admin/users").get_json()["users"]
    for user in listed:
        assert not {"access_code", "access_reset_hash", "active_session_id"} & set(user)
