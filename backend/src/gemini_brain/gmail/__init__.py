"""
gmail — Read-only access to a person's own Gmail for the agent (mail connector plan; demo of phase 4).

One person connects their mailbox with Google sign-in (scope gmail.readonly only: nothing in the mailbox is ever
changed, labelled or sent). The refresh token is stored encrypted, one file per Accutax AI user. The agent can then
search mail, read one email and read an attachment through the same reader as files attached in chat.

Off unless GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REDIRECT_URI and GMAIL_TOKEN_KEY are all set.
"""
from __future__ import annotations

from gemini_brain.config.settings import settings

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def enabled() -> bool:
    return all((settings.gmail_client_id, settings.gmail_client_secret, settings.gmail_redirect_uri,
                settings.gmail_token_key))
