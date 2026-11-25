"""
check.py — Before a demo: is this person's Gmail connected, does the token still work, and what is newest?

    python -m gemini_brain.gmail.check <accutax_ai_user_id> [gmail search words]

Prints the mailbox, whether a fresh access token could be had, and the date, sender domain and subject of up to
five matching emails. Read only; run it on the server as the service's user.
"""
from __future__ import annotations

import sys

from gemini_brain import gmail
from gemini_brain.gmail import client, oauth, store


def main(argv: list[str]) -> int:
    if len(argv) < 2 or not argv[1].isdigit():
        print(__doc__)
        return 2
    if not gmail.enabled():
        print("Gmail is off: set GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REDIRECT_URI and GMAIL_TOKEN_KEY.")
        return 1
    user_id = int(argv[1])
    rec = store.load(user_id)
    if rec is None:
        print(f"User {user_id}: Gmail not connected.")
        return 1
    print(f"User {user_id}: connected mailbox {rec.get('email') or '(unknown)'}")
    try:
        oauth.access_token(user_id)
        print("Token: works")
        found = client.search(user_id, " ".join(argv[2:]) or "has:attachment newer_than:30d", 5)
    except (oauth.GmailAuthError, client.GmailApiError) as e:
        print(f"Token: FAILED ({e.message})")
        return 1
    print(f"Matching emails (about {found.get('estimated_total')}):")
    for m in found["messages"]:
        files = ", ".join(a["filename"] for a in m["attachments"]) or "no attachments"
        print(f"  {(m['date'] or '')[:10]}  {m['from']['domain'] or '?':<24} {m['subject'][:60]}  [{files}]")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
