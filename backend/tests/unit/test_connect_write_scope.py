"""The Connect dialog's write switch: off asks Google and Microsoft for read only, even with actions on."""
from urllib.parse import parse_qs, urlparse


def test_gmail_write_switch(monkeypatch):
    from gemini_brain import gmail
    from gemini_brain.config.settings import settings
    monkeypatch.setattr(settings, "gmail_actions_enabled", True)
    assert gmail.requested_scope(True) == gmail.MODIFY_SCOPE
    assert gmail.requested_scope(False) == gmail.READ_SCOPE
    monkeypatch.setattr(settings, "gmail_actions_enabled", False)
    assert gmail.requested_scope(True) == gmail.READ_SCOPE


def test_outlook_write_switch(monkeypatch):
    from gemini_brain import outlook
    from gemini_brain.config.settings import settings
    monkeypatch.setattr(settings, "outlook_actions_enabled", True)
    assert outlook.MODIFY_SCOPE in outlook.requested_scopes(True)
    assert outlook.READ_SCOPE in outlook.requested_scopes(False)
    assert outlook.MODIFY_SCOPE not in outlook.requested_scopes(False)


def test_gmail_auth_url_uses_switch(monkeypatch):
    from gemini_brain import gmail
    from gemini_brain.config.settings import settings
    from gemini_brain.gmail import oauth, store
    monkeypatch.setattr(settings, "gmail_actions_enabled", True)
    monkeypatch.setattr(store, "encrypt", lambda d: "state")
    url = oauth.auth_url(7, "/", write=False)
    assert parse_qs(urlparse(url).query)["scope"] == [gmail.READ_SCOPE]
