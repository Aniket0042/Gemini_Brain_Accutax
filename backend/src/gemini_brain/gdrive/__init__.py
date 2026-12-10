"""
gdrive — A person's own Google Drive for the agent (read only).

It uses the Gmail Google client (same client id, secret and token key) with the Drive scope drive.readonly. The Google
project needs the Drive API turned on, the scope added, and one more redirect address (GDRIVE_REDIRECT_URI). While the
app is in Testing only the listed test users can connect and their sign-in expires after 7 days, as for Gmail.
drive.readonly is a restricted scope: public use needs Google's verification.

The agent can search files and read one (gdrive/tool.py). Google Docs, Sheets and Slides are exported to PDF or Excel
first. Nothing is written, moved, shared or deleted: no write scope is ever asked for. The refresh token is stored
encrypted, one file per Accutax AI user.

Off unless GDRIVE_ENABLED is true and the Gmail Google client settings (client id, secret, token key, redirect
address) are set.
"""
from __future__ import annotations

import os
from pathlib import Path

from gemini_brain.config.settings import settings

READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
LABEL = "Google Drive"
KEY = "gdrive"


SAVE_SCOPE = "https://www.googleapis.com/auth/drive.file"


def requested_scope() -> str:
    """Read only, or (FILE_SAVE_ENABLED) also drive.file: only files this app creates, for a saved report."""
    return f"{READ_SCOPE} {SAVE_SCOPE}" if settings.file_save_enabled else READ_SCOPE


def can_read(record) -> bool:
    return READ_SCOPE in str((record or {}).get("scope") or "").split()


def can_write(record) -> bool:
    return SAVE_SCOPE in str((record or {}).get("scope") or "").split()


def client_id() -> str:
    return settings.gmail_client_id


def client_secret() -> str:
    return settings.gmail_client_secret


def token_key() -> str:
    return settings.gmail_token_key


def redirect_uri() -> str:
    if settings.gdrive_redirect_uri:
        return settings.gdrive_redirect_uri
    return settings.gmail_redirect_uri.replace("/gmail/callback", "/gdrive/callback") \
        if "/gmail/callback" in (settings.gmail_redirect_uri or "") else ""


def return_url() -> str:
    return settings.gmail_return_url


def token_dir() -> str:
    if settings.gdrive_token_dir:
        return settings.gdrive_token_dir
    base = settings.gmail_token_dir
    return str(Path(os.path.dirname(base.rstrip("/\\"))) / "gdrive") if base else ""


def enabled() -> bool:
    return bool(settings.gdrive_enabled and client_id() and client_secret() and redirect_uri() and token_key())
