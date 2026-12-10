"""
sharepoint — A person's own SharePoint sites and OneDrive for the agent (read only), through Microsoft Graph.

It uses the Outlook Entra app (same client id, secret, token key) with two more delegated permissions: Files.Read.All
and Sites.Read.All. Both need a tenant admin's consent once. Work and school accounts only: a personal Microsoft
account has no SharePoint, so the sign-in audience is `organizations` even when Outlook uses `common`.

The agent can search files, list a folder and read a file (sharepoint/tool.py). Nothing is written, moved, shared or
deleted: no write scope is ever asked for. The refresh token is stored encrypted, one file per Accutax AI user.

Off unless SHAREPOINT_ENABLED is true and the Outlook app settings (client id, secret, token key, redirect address)
are set.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, List

from gemini_brain.config.settings import settings

BASE_SCOPES = ("offline_access", "openid", "User.Read")
FILE_SCOPES = ("Files.Read.All", "Sites.Read.All")
LABEL = "SharePoint"
KEY = "sharepoint"


SAVE_SCOPES = ("Files.ReadWrite.All", "Sites.Read.All")


def requested_scopes() -> List[str]:
    """Read only, or (FILE_SAVE_ENABLED) read and write: the person's files can then receive a saved report."""
    return [*BASE_SCOPES, *(SAVE_SCOPES if settings.file_save_enabled else FILE_SCOPES)]


def normalize_scopes(raw: Iterable[str] | str | None) -> List[str]:
    items = raw.split() if isinstance(raw, str) else list(raw or [])
    return [s.rsplit("/", 1)[-1].lower() for s in items if s]


def can_read(record) -> bool:
    have = normalize_scopes((record or {}).get("scope"))
    return "files.read.all" in have or "files.readwrite.all" in have


def can_write(record) -> bool:
    """Whether a stored sign-in allows saving a file (it was connected with Files.ReadWrite.All)."""
    return "files.readwrite.all" in normalize_scopes((record or {}).get("scope"))


def client_id() -> str:
    return settings.outlook_client_id


def client_secret() -> str:
    return settings.outlook_client_secret


def token_key() -> str:
    return settings.outlook_token_key


def tenant() -> str:
    t = (settings.outlook_tenant or "common").strip() or "common"
    return "organizations" if t == "common" else t


def redirect_uri() -> str:
    if settings.sharepoint_redirect_uri:
        return settings.sharepoint_redirect_uri
    return settings.outlook_redirect_uri.replace("/outlook/callback", "/sharepoint/callback") \
        if "/outlook/callback" in (settings.outlook_redirect_uri or "") else ""


def return_url() -> str:
    return settings.outlook_return_url


def token_dir() -> str:
    if settings.sharepoint_token_dir:
        return settings.sharepoint_token_dir
    base = settings.outlook_token_dir
    return str(Path(os.path.dirname(base.rstrip("/\\"))) / "sharepoint") if base else ""


def enabled() -> bool:
    return bool(settings.sharepoint_enabled and client_id() and client_secret() and redirect_uri() and token_key())
