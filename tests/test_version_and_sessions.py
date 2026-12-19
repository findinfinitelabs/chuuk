"""The version endpoint the update toast polls, and active sessions that
survive a restart because they are read back from the user record."""

from unittest.mock import MagicMock

import app as app_module


def test_api_version_reports_first_release(client):
    data = client.get("/api/version").get_json()
    assert data["version"].count(".") == 3
    assert data["title"]


def test_active_session_is_read_from_user_record_after_restart(monkeypatch):
    """A new container starts with an empty cache; the session id stored on
    the user record keeps the person signed in."""
    user_db = MagicMock()
    user_db.is_connected.return_value = True
    user_db.get_active_session.return_value = "abc123"
    monkeypatch.setattr(app_module, "get_user_db", lambda: user_db)
    app_module._active_sessions.clear()
    assert app_module._get_active_session("Chris@Example.com") == "abc123"
    user_db.get_active_session.assert_called_once_with("chris@example.com")
    # Cached afterwards: no second read.
    assert app_module._get_active_session("chris@example.com") == "abc123"
    user_db.get_active_session.assert_called_once()
    app_module._set_active_session("chris@example.com", "def456")
    user_db.set_active_session.assert_called_once_with("chris@example.com", "def456")
    app_module._clear_active_session("chris@example.com")
    user_db.clear_active_session.assert_called_once_with("chris@example.com")
    assert "chris@example.com" not in app_module._active_sessions


def test_newest_release_explains_each_change():
    """The What's new window is built from the features of the newest release:
    each names its page, says how it works and gives steps to try."""
    import json
    from pathlib import Path

    newest = json.loads(Path(app_module._RELEASES_FILE).read_text(encoding="utf-8"))["releases"][0]
    assert newest.get("features"), "add features to the new release entry"
    for feature in newest["features"]:
        for key in ("page", "path", "title", "how"):
            assert feature.get(key, "").strip(), key
        assert feature["path"].startswith("/")
        assert feature["example"]["goal"].strip()
        assert len(feature["example"]["steps"]) >= 2
