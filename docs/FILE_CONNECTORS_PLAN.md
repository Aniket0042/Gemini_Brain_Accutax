# Google Drive and SharePoint connectors: plan

Status, 9 Dec 2026: built (read only, both connectors together) and committed on deploy/vm-3535. Setup steps: FILE_CONNECTORS_DEMO.md. Not yet deployed.

## What the person gets

Connect Google Drive or SharePoint (and OneDrive) from the same mail popup, then ask in chat:

- "Find the Desert Line contract in Drive."
- "Read the November statement in the Finance folder and compare it with the bills."
- "Which files in the Bills folder changed this week?"

The agent searches, opens a file and answers from it. It never writes, moves, shares or deletes anything in this first
version.

## How it fits what already exists

The Gmail and Outlook connectors already solved the hard parts. The new ones copy them:

| Need | Reuse |
|---|---|
| Sign-in, encrypted token per user, status, connect, callback, disconnect | The pattern in `outlook/oauth.py`, `outlook/store.py` and `api/outlook_routes.py` |
| Reading a PDF, image, Word, Excel or CSV | `gmail/tool.py` `read_file_bytes` (the chat file reader, with page limits) |
| No full addresses or personal data to the model | The same privacy masking the mail tools use |
| The popup | `GmailModal.jsx`, one more tab each |

New packages: `gdrive/` and `sharepoint/`, each with `__init__.py`, `oauth.py`, `store.py`, `client.py`, `tool.py`, plus
`api/gdrive_routes.py` and `api/sharepoint_routes.py`. Each is off unless its own settings are present.

## Agent tools

| Tool | Does |
|---|---|
| `drive_search_files` | Search by words, folder, type and modified date. Returns name, folder path, type, size, modified date, a short file number. |
| `drive_read_file` | Read one file by number through the chat file reader. Google Docs, Sheets and Slides are exported to PDF or Excel first. |
| `sharepoint_search_files` | Same, across the sites and the OneDrive the person can open. |
| `sharepoint_read_file` | Same. |

Rules carried over from the mail tools:

- The model sees a short id (for example `fd_3f9a2c1b`), never the 150-character Graph id. The server maps it back. This
  avoids the failure we saw with long Outlook ids.
- File text is marked as untrusted data, never instructions.
- Files over a size limit, or of a type the reader cannot open, give a clear note instead of an error.
- Search also matches file names (Outlook search missed names like `Nimbus_Invoice_NCH-26-0310.pdf`; test this early).

## Sign-in and permissions

**SharePoint and OneDrive** use the Entra app we already have. Add two delegated permissions: `Files.Read.All` and
`Sites.Read.All`.

- Work and school accounts: both need admin consent. The Zereco tenant admin clicks "Grant admin consent" once.
- Personal accounts (outlook.com) have OneDrive only, and use `Files.Read`.
- The Outlook and SharePoint connections stay separate tokens, so a person can connect one without the other.

**Google Drive** uses the "Accutaxconnectors" Google project.

- Turn on the Google Drive API and add the scope `drive.readonly`.
- `drive.readonly` is a restricted scope. While the app is in Testing it works for listed test users only, and the token
  expires after 7 days, exactly like Gmail today. Production needs Google verification and a security assessment.
- Fallback if that is too heavy later: `drive.file` (only files the person picks) with the Google file picker.

## Server routes and the gateway

New routes: `/api/v1/gdrive/*` and `/api/v1/sharepoint/*` (status, connect, complete, disconnect, callback).

- On the VM nothing else is needed.
- On EC2 the browser reaches the AI through the Accutax API gateway, which has an allow-list. The new routes must be
  added to it, as in backend PR #56. Do this as one small backend PR, early, so review runs while we build.
- The two callback paths also need an exact-path block in the `assistant.zereco.ai` nginx site, like the Gmail and Outlook
  ones.

## Build order

1. Shared file layer: short ids, search result shape, read through `read_file_bytes`, size and type limits.
2. SharePoint connector (Graph search, drive items, download). Unit tests with a fake Graph, as for Outlook.
3. Google Drive connector (Drive v3 `files.list`, `files.get`, `files.export`). Unit tests with a fake Drive.
4. Settings, routes, popup tabs, agent wiring, prompt text for "when both are connected".
5. Docs and a test sheet with sample files in Drive and SharePoint, like `Outlook_Demo_Files`.
6. Deploy to the VM, test with FireShot PDFs, then EC2 after the gateway PR is merged.

## What the user does

- Entra: add `Files.Read.All` and `Sites.Read.All`, then grant admin consent.
- Google: enable the Drive API and add `drive.readonly`.
- Put a few of the demo PDFs in a Drive folder and a SharePoint library.

## Not in this version

- Saving, moving, renaming, sharing or deleting files. A later phase can add cards for "save this export to a folder",
  clicked by the person, with write scopes and a new consent.
- Searching inside every file's text on the provider side beyond what Drive and Graph search already return.
- Automatic watching of folders for new bills (a bot feature, after this).

## Risks

- Admin consent can block SharePoint on a customer tenant. Test tenant first.
- Large libraries make search slow: cap results and the number of files scanned, like the mail fallback.
- Drive restricted scope means test-users-only until Google verifies the app.
