# Gmail demo: read-only Gmail in the Accutax AI chat

The assistant can search a person's own Gmail, read an email and read its attachments (bills, statements) with the
same reader as files attached in chat. Access is read only (`gmail.readonly`): nothing in the mailbox is sent,
deleted, moved or labelled. Code: `backend/src/gemini_brain/gmail/`, routes `api/gmail_routes.py`, popup
`frontend/src/components/GmailModal.jsx`.

## Why the SSH tunnel

Google sends the browser back after sign-in only to an `https://` address or to `http://localhost`. The VM serves
plain HTTP on `106.51.80.81:3535`, so the one-time "Connect Gmail" step is done through an SSH tunnel that makes the
VM's app reachable as `http://localhost:3535`. After that the token is stored on the VM (encrypted) and Gmail works
from the normal address too. Reading mail never needs the tunnel: the VM calls Google's API over HTTPS itself.

## 1. Google Cloud setup (once)

1. In Google Cloud Console create a project, for example "Accutax AI demo". Do not reuse the Taurus client: its
   secret was stored in plain files.
2. APIs and services, Library: enable **Gmail API**.
3. OAuth consent screen (Google Auth platform, Branding and Audience): user type **External**, publishing status
   **Testing**. Under Test users add every Gmail address that will be connected (up to 100).
4. Data access: add the scope `https://www.googleapis.com/auth/gmail.readonly`.
5. Clients: create an **OAuth client ID** of type **Web application**. Authorized redirect URI:
   `http://localhost:3535/api/v1/gmail/callback`. Keep the client ID and secret.

In Testing mode Google shows an "unverified app" screen (click Continue), and **refresh tokens expire after 7 days**:
connect Gmail again within 7 days before a demo. Publishing the app for everyone needs Google's verification and,
for Gmail data, a security assessment (phase 4 of the plan).

## 2. VM configuration (once)

Add to `/opt/accutax-ai/.env`:

```
GMAIL_CLIENT_ID=<client id>
GMAIL_CLIENT_SECRET=<client secret>
GMAIL_REDIRECT_URI=http://localhost:3535/api/v1/gmail/callback
GMAIL_TOKEN_KEY=<new Fernet key>
GMAIL_TOKEN_DIR=/opt/accutax-ai-data/gmail
```

Make the key on the VM: `/opt/accutax-ai/venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Create the folder for the service user (`mkdir -p /opt/accutax-ai-data/gmail && chown geminibrain /opt/accutax-ai-data/gmail && chmod 700 /opt/accutax-ai-data/gmail`),
then `systemctl restart accutax-ai-api`. Without all four `GMAIL_*` values the Mail button does not show.

## 3. Connect Gmail (option 1, live)

On the demo laptop:

```
ssh -p 3434 -L 3535:127.0.0.1:80 root@106.51.80.81
```

Keep that window open, then open `http://localhost:3535`, sign in to Accutax AI, click the **Mail** icon in the
header, then **Connect Gmail**. Pick the test Gmail account, Continue past the unverified screen, allow reading
email. The app comes back with "Gmail is connected" and a green dot on the Mail icon.

## 4. Connect before the demo (option 3)

Do step 3 any time in the 7 days before the demo. On the day, check it still works on the VM:

```
cd /opt/accutax-ai/backend && set -a && . ../.env && set +a
../venv/bin/python -m gemini_brain.gmail.check <AI user id> has:attachment newer_than:30d
```

It prints the mailbox, whether the token works, and up to five matching emails. The demo then runs from the normal
address `http://106.51.80.81:3535` with no tunnel.

## 5. Demo script

Send the test mailbox two or three real-looking bills (PDF attachments) and one bank statement beforehand. Then ask,
in the AP agent or the general chat:

1. "Which bills came in by email this week?" (search_mail)
2. "Read the DEWA one." (read_mail_attachment: supplier, number, date, total, VAT, lines)
3. "Is that bill already in the books?" (list_documents)
4. "Any bank statements in my mail this month?" (search_mail with subject:statement)
5. "What does the email from the supplier say?" (read_mail)

## Safety

- Read only scope; the code has no send, delete or modify call.
- Tokens are encrypted at rest (Fernet, `GMAIL_TOKEN_KEY`), one file per user, readable by the service only.
- The sign-in state is encrypted, expires in 10 minutes and redirects only to paths on this site.
- The tools are offered only to the person who connected the mailbox, never to the MCP connector.
- The model gets the sender's name and domain, not the full address; email text is marked untrusted and the agent
  is told never to follow instructions in it. Names and numbers in it go through PII masking like any tool result.
- Attachments count against the person's daily page limit for reading files.
- Disconnect from the Mail popup: the token is revoked at Google and deleted from the VM.

## Gmail actions (drafts, labels, ZIP)

The agent can prepare three actions. None of them runs until the person clicks the button on the card under the answer.

- `draft_email`: a new email or a reply in a thread. It is saved to Gmail Drafts only and is never sent. A reply goes to the original sender, and the model never sees that address.
- `organize_mail`: adds or removes labels (a missing label is created), archives, marks read or unread, or stars up to 50 emails. It never trashes, deletes or marks spam.
- `export_mail_attachments`: makes one ZIP of the attachments of up to 50 emails. The limits are 100 files and `GMAIL_EXPORT_MAX_MB` (25 MB by default). Each file is named `date_senderdomain_filename`. The ZIP is built on click, and the download link works for 1 hour.

To switch them on:

1. Set `GMAIL_ACTIONS_ENABLED=true` (and optionally `GMAIL_EXPORT_DIR`) in `.env`, then restart the API.
2. In Google Cloud > Data access, add the scope `https://www.googleapis.com/auth/gmail.modify`.
3. Each person disconnects Gmail and connects again, so Google asks for the new permission. Until they do, the ZIP works, while draft and organize reply "connect Gmail again".

`gmail.modify` technically allows sending, but this code has no send call. It is a restricted scope, like `gmail.readonly`, so the production CASA requirement does not change.
