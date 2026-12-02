# Outlook connector: demo setup

The Outlook connector (`backend/src/gemini_brain/outlook/`) works like the Gmail connector. A person connects their
own Outlook from the Inbox icon in the header. The agent can then:

- search mail
- read emails and attachments
- prepare drafts, category or folder changes, and ZIPs of attachments

Nothing changes in Outlook until the person clicks the card's button. It never sends or deletes mail.

## 1. Microsoft Entra app (one time)

1. Go to https://entra.microsoft.com, then **App registrations**, then **New registration**.
2. Name: `Accutax AI Outlook demo`.
3. Supported account types: **Accounts in any organizational directory and personal Microsoft accounts**.
4. Redirect URI: platform **Web**, `http://localhost:3535/api/v1/outlook/callback`.
5. Open **Certificates & secrets**, then **New client secret** (24 months). Copy the **Value** once. Do not paste it
   into chat or commit it.
6. Open **API permissions**, then **Add**, then **Microsoft Graph**, then **Delegated**, and add:
   - `offline_access`
   - `openid`
   - `User.Read`
   - `Mail.ReadWrite`

   Do not add `Mail.Send`.
7. Copy the **Application (client) ID** from Overview.

## 2. Server settings (`/opt/accutax-ai/backend/.env` on the VM)

```
OUTLOOK_CLIENT_ID=<application id>
OUTLOOK_CLIENT_SECRET=<secret value>
OUTLOOK_REDIRECT_URI=http://localhost:3535/api/v1/outlook/callback
OUTLOOK_TENANT=common
OUTLOOK_TOKEN_KEY=<Fernet key>
OUTLOOK_TOKEN_DIR=/opt/accutax-ai-data/outlook
OUTLOOK_ACTIONS_ENABLED=true
```

Outlook is off until the client id, the secret, the redirect URI and the token key are all set. Restart
`accutax-ai-api` after changing them.

## 3. Connecting over plain HTTP

Microsoft accepts `http://` only for `localhost`. On the VM's HTTP address, click **Connect Outlook**. A Microsoft tab
opens. Sign in and accept. The tab then lands on a `localhost` page that does not load. Copy that address and paste it
into the popup, then click **Finish connecting**.

With an SSH tunnel on port 3535, open the app at `http://localhost:3535` instead. The redirect then completes on its own.

## Notes

- Personal `@outlook.com` accounts open links in outlook.live.com. Work accounts open links in outlook.office.com.
- Microsoft has no way to revoke one app's token. **Disconnect** deletes the token here and links to the account's
  app permissions page, where the person can remove the app.
- A work tenant may need an admin to approve the app the first time.
