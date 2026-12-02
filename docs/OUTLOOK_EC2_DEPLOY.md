# Outlook (and optional Gmail) on EC2: deploy steps

Status: prepared 2 Dec 2026. Nothing on EC2 has been changed. EC2 SSH timed out from the development PC on 2 Dec, so
the server's current state was not read. Check step 1 first.

## What is where

- AI chat page: `https://accutax-ai-chat.netlify.app`. Netlify proxies `/api` to the EC2 AI (checked: `/api/v1/health`
  answers 200 through Netlify).
- EC2 AI API: `https://13-205-100-89.sslip.io`, service `accutax-ai-api` on 127.0.0.1:8011, code in `/opt/accutax-ai`.
- Dashboard: `https://zereco.ai`. It opens the AI chat page with a handoff code.
- EC2 does not have the Outlook code yet: `/api/v1/outlook/status` answers 404 on the sslip.io address.

## The redirect address

Microsoft sends the browser back to one fixed address. Use the address of the **chat page**, not the API host, so the
person ends up on the page they started from:

```
https://accutax-ai-chat.netlify.app/api/v1/outlook/callback
```

Netlify forwards it to the EC2 API, which finishes the sign-in and redirects to `/` on the same site. Gmail uses the
same pattern: `https://accutax-ai-chat.netlify.app/api/v1/gmail/callback`.

Because the redirect address and the page share an origin, the popup shows the direct **Connect Outlook** button.
There is no paste step.

## Steps

1. **Check EC2 first** (read-only):
   ```
   ssh -i ~/.ssh/accutax_id_rsa ubuntu@13.205.100.89
   cd /opt/accutax-ai && sudo git log --oneline -1 && sudo git status --short
   systemctl is-active accutax-ai-api
   ```
   Expect a clean tree. The bundle below assumes EC2 has commit `70daa3f` (the `origin/main` head on 2 Dec) or newer.

2. **Entra app:** open the app, then Authentication, then Add a platform or Add URI under Web. Add
   `https://accutax-ai-chat.netlify.app/api/v1/outlook/callback`. Keep the localhost one for the VM.
   The same client ID and secret work for both environments.

3. **Copy the backend code.** From the development PC:
   ```
   scp -i ~/.ssh/accutax_id_rsa C:\Users\acer\Desktop\Work\Projects\Accutax_0.1\ec2-outlook.bundle ubuntu@13.205.100.89:/tmp/
   ```
   On EC2:
   ```
   cd /opt/accutax-ai
   sudo -u geminibrain git fetch /tmp/ec2-outlook.bundle deploy/vm-3535
   sudo -u geminibrain git merge --ff-only FETCH_HEAD
   ```
   If the fetch says a prerequisite commit is missing, EC2 is behind `70daa3f`. Stop and tell the developer.
   The bundle holds 19 commits: the Gmail features and fixes, Outlook, the single mail popup, and the both-mailboxes rule.

4. **Settings** in `/opt/accutax-ai/.env` (root-owned or `geminibrain`, mode 600):
   ```
   OUTLOOK_CLIENT_ID=<same as the VM>
   OUTLOOK_CLIENT_SECRET=<same as the VM>
   OUTLOOK_REDIRECT_URI=https://accutax-ai-chat.netlify.app/api/v1/outlook/callback
   OUTLOOK_TENANT=common
   OUTLOOK_TOKEN_KEY=<new key: /opt/accutax-ai/venv/bin/python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())">
   OUTLOOK_TOKEN_DIR=/opt/accutax-ai-data/outlook
   OUTLOOK_ACTIONS_ENABLED=true
   ```
   Use a **new** token key on EC2, not the VM's. Then:
   ```
   sudo mkdir -p /opt/accutax-ai-data/outlook && sudo chown geminibrain:geminibrain /opt/accutax-ai-data/outlook && sudo chmod 700 /opt/accutax-ai-data/outlook
   ```
   Back up `.env` before editing. Type the secret on the server; do not send it through chat.

5. **Restart and check:**
   ```
   sudo systemctl restart accutax-ai-api
   curl -s http://127.0.0.1:8011/api/v1/health
   curl -s -o /dev/null -w "%{http_code}\n" https://13-205-100-89.sslip.io/api/v1/outlook/status   # 401, not 404
   ```
   Wait for health 200. The API can take a few minutes to start.

6. **The page.** The chat page is built by Netlify from the `main` branch. The Outlook popup and the single mail icon
   reach the page only after `deploy/vm-3535` is pushed to `origin` and `main` is fast-forwarded (as on 28 Oct).
   Pushing needs the repository owner's sign-in. The earlier push with the `jasoncobra3` login got a 403.
   Netlify builds the page with the EC2 (bff) sign-in mode. The popup code does not depend on the mode.

7. **Test:** open the chat page from zereco.ai, click the mail icon, choose Outlook, click **Connect Outlook**, sign in,
   and expect to land back on the chat page with "Outlook is connected."

## Optional: Gmail on the same host

- In Google Cloud, add `https://accutax-ai-chat.netlify.app/api/v1/gmail/callback` to the OAuth client's redirect URIs.
- Set `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REDIRECT_URI`, `GMAIL_TOKEN_KEY`, `GMAIL_TOKEN_DIR` and
  `GMAIL_ACTIONS_ENABLED=true` the same way.
- Gmail's read and modify scopes are restricted by Google. Until Google verifies the app, only listed test users can
  connect, and their sign-in expires after 7 days.

## Rollback

- Code: `cd /opt/accutax-ai && sudo -u geminibrain git reset --hard <previous commit>` (note it in step 1), then restart.
- Settings: restore the `.env` backup, then restart.
- Outlook off without a rollback: remove `OUTLOOK_CLIENT_SECRET` from `.env` and restart. The mail icon disappears.

## What this does not touch

- No database change. The Outlook connector keeps its tokens in files under `OUTLOOK_TOKEN_DIR`.
- The Cube service, nginx and the other services on the box.
