"""
mail_inbox — The documents that reached an organization's Accutax inbox (email forwarding, WhatsApp, supplier
e-invoices), read for the agent and the bots (mail connector plan, phase 1).

Read only. Rows come from the Accutax tables email_uploads and email_attachments, always filtered by organization id;
nothing here writes to them. What the inbox knows about a file (statement or bill, duplicate, forwarded by which
mailbox) is what the Nest processor stored in email_uploads.metadata; the bill's fields are the OCR engine's result
(email_attachments.ocr_result), only where someone ran it.
"""
