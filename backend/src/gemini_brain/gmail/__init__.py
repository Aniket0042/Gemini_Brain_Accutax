"""
gmail — A person's own Gmail for the agent (mail connector plan; demo of phase 4).

One person connects their mailbox with Google sign-in. Scope gmail.readonly, or gmail.modify while
GMAIL_ACTIONS_ENABLED is on: the agent can then prepare a draft, labels or archiving, and a ZIP of attachments
(gmail/actions.py), each done only when the person clicks the card's button. Nothing is ever sent or deleted. The refresh token is stored encrypted, one file per Accutax AI user. The agent can then
search mail, read one email and read an attachment through the same reader as files attached in chat.

Off unless GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REDIRECT_URI and GMAIL_TOKEN_KEY are all set.
"""
from __future__ import annotations

from gemini_brain.config.settings import settings

READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
#: Read, plus drafts and labels. Asked for only while GMAIL_ACTIONS_ENABLED is on. Google's gmail.modify also allows
#: sending, but this code has no send call: a draft is saved to Gmail Drafts and the person sends it there.
MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
SCOPE = READ_SCOPE  # kept for older imports


def requested_scope(write: bool = True) -> str:
    """gmail.modify when drafts and labels are on for this server and the person allowed them, else read only."""
    return MODIFY_SCOPE if settings.gmail_actions_enabled and write else READ_SCOPE


def can_modify(record) -> bool:
    """Whether a stored sign-in allows drafts and labels (it was connected with gmail.modify)."""
    return MODIFY_SCOPE in str((record or {}).get("scope") or "").split()


def enabled() -> bool:
    return all((settings.gmail_client_id, settings.gmail_client_secret, settings.gmail_redirect_uri,
                settings.gmail_token_key))
