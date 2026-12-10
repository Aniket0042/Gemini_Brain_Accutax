# File connector actions: plan

Written 10 Dec 2026. Status: Action 1 (bills to books check) deployed to the VM. Actions 2 (statement reconciliation) and 3 (draft bill from a file) built and committed locally, not deployed.
Builds on `FILE_CONNECTORS_PLAN.md` and `FILE_CONNECTORS_DEMO.md` (SharePoint, OneDrive and Google Drive are connected, read only).

Three actions, in this order:

1. **Bills to books check**: read a folder of bills and compare each with the books.
2. **Statement reconciliation**: match a supplier statement to booked bills.
3. **Draft a bill from a file** (item 6 in the earlier list): read a file and prepare a draft the person confirms.

The connectors stay read only. No Drive or SharePoint permission is added. Nothing is written to a store.

## 0. What exists and what does not

| Piece | State |
|---|---|
| Read a file from Drive or SharePoint | Built (`drive_read_file`, `sharepoint_read_file`; bill totals added in code, up to 5 files per call) |
| Search a folder, list a folder | Built (`*_search_files`, `sharepoint_list_folder`; Drive search takes `folder_id`) |
| Look up booked bills, suppliers, balances | Built (the AP agent's figure tools) |
| Duplicate and missing-detail checks on bills | Built (`review_vat`, used by the AP bot) |
| Pending-action card with confirm and discard | Built, but only for sales documents (`invoicing/`, kind `sales_document`) |
| **Create a bill or expense in Accutax** | **Not built.** No bill write path exists in `accutax_api` or `invoicing`. Needs the Accutax API route (see Action 3, step 0) |

## 1. Action 1: bills to books check

**What the person does:** "Check the bills in my Drive folder Bills against the books."

**What happens:** the agent lists the folder, reads each bill, then for each one looks in the books and reports one of:
- booked and matching,
- booked but different (amount, date or VAT),
- not booked,
- possible duplicate (same supplier and number twice, in the folder or in the books),
- missing detail (no supplier TRN, no VAT line, no invoice number).

**Build**
1. New tool `files_check_bills` (one tool for both stores; `store` argument `sharepoint` or `gdrive`, plus `folder_id` or a list of `file_id`s).
   - Lists the folder through the store's own client (no model call).
   - Reads up to 5 files per call through the shared reader (`files/reading.py`), then loops in code for more, with a cap of 25 files per run and a clear "N more not read" line.
   - For each read bill, matches in the books by supplier, bill number and amount, using the existing AP lookup functions (no new SQL).
   - Returns one table: file, supplier, number, date, total, VAT, verdict, reason. The model only writes the summary around it.
2. Verdict logic lives in code (`files/bills.py`), not in the prompt, so figures are never made up. Tolerance: amount equal to 0.01; date within 3 days is "matching".
3. A bill that cannot be read (scan too poor, protected, over the size limit) is listed as "not read" with the reason, never skipped silently.
4. AP agent profile: add the tool, a sentence in its instructions, and a step label.
5. Block type: reuse the existing table block. No new card.

**Done when:** a folder of 6 demo bills (2 booked, 1 amount differs, 1 not booked, 1 duplicate, 1 no TRN) gives the right verdict on every row, 41 existing connector tests still pass, and new tests cover each verdict.

**Size:** about 1 day.

## 2. Action 2: statement reconciliation

**What the person does:** "Reconcile the Desert Line statement in SharePoint with our books."

**What happens:** the agent reads the statement, takes its lines (date, document number, amount, balance), and matches each to booked bills and payments for that supplier. It reports matched lines, lines on the statement that are not in the books, booked bills not on the statement, and the difference in the closing balance.

**Build**
1. New tool `files_reconcile_statement` (`store`, `file_id`, optional `supplier`, optional `as_of`).
2. Statement line extraction: the shared reader already gives a table for xlsx and csv. For a PDF, use the existing model reader to produce lines in a fixed JSON shape, then validate the shape in code (date, number, debit, credit, balance). A line that fails validation goes to "not read" and is shown.
3. Matching in code (`files/statement.py`): exact document number first, then amount plus date within 3 days, each booked bill used at most once.
4. Supplier is found from the statement text by the existing supplier lookup. If more than one supplier matches, the tool returns the candidates and asks; it never guesses.
5. Output: three tables (matched, only on statement, only in books) and one line with the balance difference. All figures come from code.

**Done when:** a demo statement with 10 lines (7 match, 2 missing from the books, 1 booked bill absent from the statement) reports exactly that, and the balance difference equals the sum of the unmatched amounts.

**Size:** about 1.5 days. Risk: PDF statement layouts vary. Start with xlsx, csv and text PDFs, and say plainly when a layout cannot be read.

## 3. Action 3: draft a bill from a file

**What the person does:** "Create a bill from this file" (or after Action 1: "book the ones that are not booked").

**What happens:** the agent reads the file, then shows a card with the supplier, number, date, due date, lines, VAT and total. The person confirms or discards. Only on confirm does anything write to Accutax. The source file is never changed.

**Step 0: the write path (answered 10 Dec).** Accutax has `POST expense/create` (CreateExpenseDTO, `expense_type` BILL, `is_draft` true; used by the inbox and e-invoice drafts). It needs an `items_id` on each line, so unmatched lines go on the organization's shared `IMPORTED-LINE` item when it exists, and the card warns otherwise. Suppliers are contacts of type 5 (customers are 4): to verify on real data. Original text: Today only sales documents are written. Before building:
- Find the Accutax API route that creates a supplier bill (and the fields it requires: supplier, lines, tax codes, account).
- Confirm the permission the person's token needs and whether the route can create a **draft** (not posted) bill. A draft is the only thing this action may create.
- If the route does not exist, it is a backend request (like gateway PR #56). Actions 1 and 2 do not wait for it.

**Build (after step 0)**
1. New pending-action kind `purchase_bill`, in a new `billing/` package that mirrors `invoicing/` (draft, confirm, state). It reuses `actions/pending.py` unchanged: claim, finish, fail, discard, and the per-user and per-organization guard.
2. Tool `files_draft_bill` (`store`, `file_id`, `organization_id`): reads the file, resolves the supplier (existing supplier, or a "new supplier" line the card shows), checks for a duplicate (same supplier and number) before making the card, and stores the draft.
3. The card: reuse the sales-document card component with bill wording. Totals shown on the card are recomputed in code and must equal the file's total, or the card says "totals differ" and blocks confirm.
4. Confirm path: the payload is read from the pending store, never from the confirm request (existing rule). The created bill gets a note with the file name and store, so the audit trail points back to the file.
5. A feature switch `BILL_DRAFT_ENABLED`, off by default. Tested on the VM first.

**Done when:** a demo bill produces a card with correct lines and totals, a second request for the same bill reports the duplicate and makes no card, confirm creates one draft bill and a second confirm does nothing, and discard writes nothing.

**Size:** about 2 days after step 0 is answered.

## 4. Shared pieces

- `files/bills.py`: bill matching and verdicts (used by Actions 1 and 3).
- `files/statement.py`: statement lines and matching (Action 2).
- One tool file `files/actions_tool.py` offers the three tools when at least one store is connected. The tools take a `store` argument, so there is no tool per store.
- Step labels, the AP profile, `preview.py` and `snapshot_story.py` labels, and the `KNOWN_TOOLS` test list are updated as for the first five tools.
- PII shield: file text reaches the model through the same reader as today, so the existing shield rules apply. No new path.
- Limits: 25 files per run, 5 per read call, 10 MB per file (existing `UPLOAD_MAX_BYTES`).

## 5. Order and checkpoints

1. Action 1, unit tests, deploy to the VM, test with 6 demo bills. **Stop for review.**
2. Action 2, unit tests, deploy to the VM, test with 2 demo statements (one xlsx, one PDF). **Stop for review.**
3. Step 0 for Action 3 (find or request the write route). Build only after it is answered.
4. One paid evaluation at the end of Actions 1 and 2 together, not one per step.

## 6. Test files to prepare

Put these in the Drive folder `Bills` and the SharePoint library `Bills`:
- 6 bills: Falcon (booked), Desert Line 1 and 2 (booked, one amount differs), Nimbus (not booked), Al Noor (no supplier TRN), and a repeat of Falcon (duplicate).
- 2 statements for Desert Line: one xlsx and one PDF, with 10 lines each.
- The books side needs matching bills in a test organization (orgs 24 to 33 exist with seed data).

## 7. Out of scope

Writing, moving, renaming or sharing files in a store; posting a bill (only drafts); bank statements (a later, separate plan); automatic runs without a person asking (the folder watch is a bot, planned separately).

## 8. As built (10 Dec 2026)

- **Action 2** `files_reconcile_statement` (`files/statement.py`, `files/actions_tool.py`): Excel and CSV statements are read in code (header row with Date and Debit, Credit or Amount); PDF statements use the chat reader's statement lines. Matching by number, then by amount and date; the three lists and totals are worked out in code. Payments and credits are listed, not matched.
- **Action 3** `files_draft_bill` (`billing/bill.py`): reads one bill, refuses statements, credit notes, bills with no number and figures that do not add up, stops when the bill is already in the books, finds the supplier by tax number then name, makes the card (the sales-document card with supplier wording) and saves with `POST expense/create`, `is_draft` true, only when the person clicks.
- **Off by default.** `files_draft_bill` is an opt-in write tool: name it in `AI_WRITE_TOOLS` (for example `AI_WRITE_TOOLS=files_draft_bill`; naming only it keeps the other write tools on). `AI_WRITE_ACTIONS_ENABLED` must be on.
- Not verified on real data: supplier contact type 5, the `IMPORTED-LINE` item, the shape of the `expense/create` answer.

- **Action 8** `files_save_report` (`files/save.py`, `sharepoint/upload.py`, `gdrive/upload.py`): saves a file made in chat (newest of this chat, or `artifact_id`) to SharePoint / OneDrive or Google Drive after a card click. Creates a new file only: SharePoint renames on a name clash, Drive always creates. Google: `drive.file` scope, folder "Accutax AI Reports" in My Drive (the app sees only what it made). Microsoft: `Files.ReadWrite.All`, a named folder or "Accutax AI Reports" in OneDrive.
- **Off by default.** `FILE_SAVE_ENABLED=true` makes the connectors ask for the write permission at sign-in. Anyone already connected must disconnect and connect again, or the tool stays hidden. Microsoft: the Entra app needs delegated `Files.ReadWrite.All` added and admin consent. Google: add the `drive.file` scope to the consent screen.
