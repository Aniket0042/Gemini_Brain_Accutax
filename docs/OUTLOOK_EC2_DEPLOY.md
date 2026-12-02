# Outlook (and optional Gmail) on EC2

Status, 2 Dec 2026: the code, the page and the settings are on EC2. Outlook stays off until `OUTLOOK_CLIENT_ID` and
`OUTLOOK_CLIENT_SECRET` are added (step 3).

## How EC2 is laid out

- `https://assistant.zereco.ai` serves static files only (nginx site `accutax-assistant`, root
  `/var/www/accutax-assistant/current`). It does not forward `/api`.
- The page is built with `VITE_AUTH_MODE=bff`. The browser sends every AI call to `https://api.zereco.ai` (the Accutax
  API gateway), which forwards it to `https://ai-internal.zereco.ai` and then to the AI server on 127.0.0.1:8011
  (`accutax-ai-api`, code in `/opt/accutax-ai`, branch `ec2-prod`).
- `https://13-205-100-89.sslip.io` is public HTTPS on the same box. Its `/api/` location proxies straight to port 8011.

## Why the redirect address is on the sslip.io host

Microsoft sends the browser back to one fixed HTTPS address. That request carries no Accutax session, so it cannot go
through the gateway. The sslip.io host reaches the AI server directly, and the callback needs no sign-in (it trusts only
the encrypted state made when the person clicked Connect). Then `OUTLOOK_RETURN_URL` sends the person back to the chat
page. The status route reports `direct: true`, so the popup shows the one-click **Connect Outlook** button.

```
Redirect address (Entra):  https://13-205-100-89.sslip.io/api/v1/outlook/callback
Person lands back on:      https://assistant.zereco.ai/?outlook=connected
```

## Done on 2 Dec

1. Merged `deploy/vm-3535` into `ec2-prod` (clean merge, commit `1feae33`; no dependency changes) and fast-forwarded
   `/opt/accutax-ai`. EC2 was at `baec6e5` before.
2. Added these lines to `/opt/accutax-ai/.env` (backup: `/root/env.pre-outlook-1202`):
   `OUTLOOK_REDIRECT_URI`, `OUTLOOK_RETURN_URL=https://assistant.zereco.ai`, `OUTLOOK_TENANT=common`,
   `OUTLOOK_TOKEN_KEY` (generated on EC2), `OUTLOOK_TOKEN_DIR=/opt/accutax-ai-data/outlook`,
   `OUTLOOK_ACTIONS_ENABLED=true`.
3. Restarted `accutax-ai-api`. Health 200. The public callback answers with a redirect to `assistant.zereco.ai`.
4. Built the page with `VITE_BFF_API_URL=https://api.zereco.ai`, `VITE_HUB_URL=https://accounts.zereco.ai`,
   `VITE_ACCUTAX_APP_URL=https://bookkeeping.zereco.ai` and published it as release `1feae33`.

## To do

1. **Entra:** add the third Web redirect address above. Keep the localhost one (the VM).
2. **Add the app's ID and secret** on EC2 (type the secret on the server, never in chat):
   ```
   ssh -i ~/.ssh/accutax_id_rsa ubuntu@13.205.100.89
   read -p "Client ID: " ID; read -s -p "Secret value: " S; echo; printf "OUTLOOK_CLIENT_ID=%s\nOUTLOOK_CLIENT_SECRET=%s\n" "$ID" "$S" | sudo tee -a /opt/accutax-ai/.env >/dev/null; sudo systemctl restart accutax-ai-api; echo saved
   ```
3. **Test:** open the chat page, click the mail icon, choose Outlook, click **Connect Outlook**.
4. **If the mail icon does not appear:** the gateway (`api.zereco.ai`, the Nest service) may not forward
   `/api/v1/outlook/*` to the AI server. That allow-list is in the Nest repository, not this one.

## Rollback

- Page: `sudo ln -sfn /var/www/accutax-assistant/releases/e619531-hidehealth /var/www/accutax-assistant/current`
- Code: `cd /opt/accutax-ai && sudo -u geminibrain git reset --hard baec6e5`, then `sudo systemctl restart accutax-ai-api`
- Settings: `sudo cp -p /root/env.pre-outlook-1202 /opt/accutax-ai/.env`
- Outlook off only: remove `OUTLOOK_CLIENT_SECRET` from `.env` and restart.

## Notes

- The merge also brought the 25 commits `ec2-prod` lacked: Gmail, the Accutax inbox tools (`MAIL_INBOX_TOOLS_ENABLED`
  defaults on), the sum and due-date fixes, and the monthly VAT knowledge-base refresh.
- The log line "Failed to initialize database tables ... permission denied for schema public" was already there before
  this deploy (8 times in the 3 days before).
- Gmail on EC2 works the same way: add `https://13-205-100-89.sslip.io/api/v1/gmail/callback` to the Google OAuth
  client, set `GMAIL_*` and `GMAIL_RETURN_URL=https://assistant.zereco.ai`. Google restricts the Gmail scopes until the
  app is verified: only listed test users can connect, and their sign-in expires after 7 days.
