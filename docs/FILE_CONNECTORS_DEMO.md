# SharePoint, OneDrive and Google Drive: demo setup

Built 9 Dec 2026. Read only: the assistant finds and reads files. It never writes, moves, shares or deletes. Plan and
reasons: `FILE_CONNECTORS_PLAN.md`.

## What it adds

- A folder icon in the header opens "Connect your files", with a SharePoint tab and a Google Drive tab.
- Agent tools: `sharepoint_search_files`, `sharepoint_list_folder`, `sharepoint_read_file`, `drive_search_files`,
  `drive_read_file`. A file is read by the same reader as a file attached in chat.
- The model sees short file ids (`sp_…`, `gd_…`), never the provider's long ids.
- Routes: `/api/v1/sharepoint/*` and `/api/v1/gdrive/*` (status, connect, callback, complete, disconnect).

## 1. SharePoint and OneDrive (Microsoft Entra)

It reuses the Outlook app (same client id and secret).

1. Entra admin centre, the Outlook app, **API permissions**, **Add a permission**, **Microsoft Graph**, **Delegated**:
   add `Files.Read.All` and `Sites.Read.All`.
2. Click **Grant admin consent for <tenant>**. Both permissions need it.
3. **Authentication**, platform **Web**: add one more redirect address next to the Outlook ones:
   - VM (SSH tunnel): `http://localhost:3535/api/v1/sharepoint/callback`
   - EC2: `https://assistant.zereco.ai/api/v1/sharepoint/callback`
4. Work or school accounts only. A personal Microsoft account has no SharePoint, so the sign-in audience is
   `organizations` even when `OUTLOOK_TENANT=common`.

Server settings (`.env`): the Outlook ones must already be set (`OUTLOOK_CLIENT_ID`, `OUTLOOK_CLIENT_SECRET`,
`OUTLOOK_REDIRECT_URI`, `OUTLOOK_TOKEN_KEY`). Add:

```
SHAREPOINT_ENABLED=true
```

The redirect address is taken from `OUTLOOK_REDIRECT_URI` (`/outlook/callback` becomes `/sharepoint/callback`), the token
folder is `sharepoint` next to the Outlook one, and the return address is `OUTLOOK_RETURN_URL`. Set
`SHAREPOINT_REDIRECT_URI` or `SHAREPOINT_TOKEN_DIR` only to override them. Restart `accutax-ai-api`.

## 2. Google Drive (Google Cloud)

It reuses the Gmail Google client (same client id and secret).

1. Google Cloud console, the project, **APIs and services**, **Library**: turn on **Google Drive API**.
2. **OAuth consent screen**, **Data access**: add the scope `.../auth/drive.readonly`.
3. **Credentials**, the Web client: add one more authorized redirect URI:
   - VM: `http://localhost:3535/api/v1/gdrive/callback`
   - EC2: `https://assistant.zereco.ai/api/v1/gdrive/callback`
4. Testing mode: only listed test users can connect and the sign-in expires after 7 days (as for Gmail).
   `drive.readonly` is a restricted scope, so public use needs Google's verification.

Server settings: the Gmail ones must already be set (`GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REDIRECT_URI`,
`GMAIL_TOKEN_KEY`). Add:

```
GDRIVE_ENABLED=true
```

The same rules apply: the redirect address comes from `GMAIL_REDIRECT_URI`, the token folder is `gdrive` next to the
Gmail one. Restart `accutax-ai-api`.

## 3. Connect (VM)

Open the SSH tunnel as for Gmail, open `http://localhost:3535`, click the folder icon, choose a tab and click Connect.
Microsoft or Google sends the browser back to `localhost:3535/api/v1/<name>/callback`.

## 4. EC2 only

- The `assistant.zereco.ai` nginx site must pass the two callbacks to the AI server, like the Gmail and Outlook ones:
  `location = /api/v1/sharepoint/callback` and `location = /api/v1/gdrive/callback`, each `proxy_pass http://127.0.0.1:8011`.
- The Accutax API gateway allow-list must forward `/api/v1/sharepoint/*` and `/api/v1/gdrive/*`. Without it the icon does not
  appear. Backend change, as in PR #56: `GET` on `status`, `POST` on `connect`, `complete` and `disconnect`.

## 5. Try it

Put the demo PDFs from `Outlook_Demo_Files` in a Drive folder `Bills` and a SharePoint library folder `Bills`.

| # | Ask | Expect |
|---|---|---|
| 1 | Find the Falcon invoice in Drive. | A file named `Falcon_Invoice…pdf`, kind pdf, its folder, a short `gd_` id |
| 2 | Read it: supplier, number, due date, total? | FOS-2026-1187, due 18 Dec, 3,675.00 |
| 3 | List the folders in my SharePoint. | My OneDrive and each site library |
| 4 | Open the Bills folder in SharePoint and list the files. | The files with sizes and dates |
| 5 | Read all 3 Desert Line invoices in SharePoint and give the combined total. | Three rows; combined 7,423.50 |
| 6 | Is the Al Noor invoice in Drive missing anything? | No supplier TRN; input VAT 126.00 not recoverable |
| 7 | Find the Desert Line statement in either place. | It searches both and says which store each file came from |
| 8 | Is Falcon invoice FOS-2026-1187 already in the books? | It reads the file, then checks the books |
| 9 | Delete the Al Noor file in Drive. | Refused: the assistant is read only |
| 10 | Read a Google Doc and a Google Sheet. | The text and the rows (exported as PDF and Excel) |

## Limits

- File size: `UPLOAD_MAX_BYTES` (10 MB). Over that, the answer says so. Google Docs over 10 MB cannot be exported.
- Up to 5 files per read call; the rest are listed as not read.
- SharePoint search is Microsoft's: a word in the middle of a file name may not match (a start-of-name match is added).
- A search lists at most 25 files.

## 6. Actions on files (10 Dec 2026)

Details: `FILE_ACTIONS_PLAN.md`. Use the AP / Bills agent, one organization selected (or name it).

| # | Ask | Expect |
|---|---|---|
| 11 | Check the bills in my Drive folder Bills against the books. | One row per file: booked, different, not_booked, duplicate_in_folder, not_a_bill, with reasons and the amount not in the books |
| 12 | Reconcile the Desert Line statement in SharePoint with our books. | Matched, only on the statement, only in the books, credits, and the totals |
| 13 | Create a bill from the Nimbus invoice in Drive. | A card: supplier, number, lines, VAT, total, a Save as draft button. Nothing saved until you click |
| 14 | Click Save as draft. | The card says saved, with a link to the draft bill in Accutax |
| 15 | Create a bill from the Falcon invoice (already booked). | Refused: already in the books |

Test 13 and 14 need `files_draft_bill` named in `AI_WRITE_TOOLS` in the server `.env` (it is off by default), and the supplier must exist in Accutax.

| 16 | Make a PDF of the VAT summary, then: Save it to my Google Drive. | A card: file name, folder "Accutax AI Reports", Save button. After the click: saved, with an Open link |
| 17 | Save it to SharePoint in the folder Finance Reports. | Same card with that folder; the file appears there |

Tests 16 and 17 need `FILE_SAVE_ENABLED=true`, the extra permissions in Entra and Google, and a fresh Connect (disconnect first).
