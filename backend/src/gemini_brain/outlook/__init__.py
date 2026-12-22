"""
outlook — A person's own Outlook mailbox (outlook.com, Hotmail, Microsoft 365) for the agent, through Microsoft Graph.
The Outlook side of the mail connector plan; it mirrors gmail/.

One person connects their mailbox with Microsoft sign-in (Entra, multi-tenant plus personal accounts). Permission
Mail.Read, or Mail.ReadWrite while OUTLOOK_ACTIONS_ENABLED is on: the agent can then prepare a draft or reply,
categories / folders / archive / mark read, and a ZIP of attachments (outlook/actions.py), each done only when the
person clicks the card's button. Nothing is ever sent or deleted: Mail.Send is never asked for. The refresh token is
stored encrypted, one file per Accutax AI user.

Off unless OUTLOOK_CLIENT_ID, OUTLOOK_CLIENT_SECRET, OUTLOOK_REDIRECT_URI and OUTLOOK_TOKEN_KEY are all set.
"""
from __future__ import annotations

from typing import Iterable, List

from gemini_brain.config.settings import settings

#: Asked for always: a refresh token, the sign-in's tenant (openid), the mailbox address (User.Read).
BASE_SCOPES = ("offline_access", "openid", "User.Read")
READ_SCOPE = "Mail.Read"
#: Read plus drafts, categories and moving mail between folders. Never Mail.Send.
MODIFY_SCOPE = "Mail.ReadWrite"
#: The tenant id Microsoft gives every personal account (outlook.com, hotmail.com, live.com).
PERSONAL_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"


def requested_scopes(write: bool = True) -> List[str]:
    """Mail.ReadWrite when drafts and categories are on for this server and the person allowed them, else Mail.Read."""
    return [*BASE_SCOPES, MODIFY_SCOPE if settings.outlook_actions_enabled and write else READ_SCOPE]


def normalize_scopes(raw: Iterable[str] | str | None) -> List[str]:
    """Scope names without the Graph prefix, lower case ('https://graph.microsoft.com/Mail.Read' -> 'mail.read')."""
    items = raw.split() if isinstance(raw, str) else list(raw or [])
    return [s.rsplit("/", 1)[-1].lower() for s in items if s]


def can_read(record) -> bool:
    granted = normalize_scopes((record or {}).get("scope"))
    return READ_SCOPE.lower() in granted or MODIFY_SCOPE.lower() in granted


def can_modify(record) -> bool:
    """Whether a stored sign-in allows drafts and changes (it was connected with Mail.ReadWrite)."""
    return MODIFY_SCOPE.lower() in normalize_scopes((record or {}).get("scope"))


def personal(record) -> bool:
    """A personal Microsoft account (outlook.com): its web app lives at outlook.live.com, not outlook.office.com."""
    return (record or {}).get("tenant_id") == PERSONAL_TENANT


def web_base(record) -> str:
    return "https://outlook.live.com/mail/0/" if personal(record) else "https://outlook.office.com/mail/"


def enabled() -> bool:
    return all((settings.outlook_client_id, settings.outlook_client_secret, settings.outlook_redirect_uri,
                settings.outlook_token_key))
