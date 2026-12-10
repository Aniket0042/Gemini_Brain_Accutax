"""billing: a draft supplier bill prepared from a file in a connected store (SharePoint, OneDrive, Google Drive).

The assistant reads the file, checks the books for the same bill, finds the supplier, works out the lines and totals in
code and shows a card. Nothing is written to Accutax until the person clicks Save as draft (invoicing/confirm.py runs
POST expense/create with is_draft true, as that person). The file in the store is never changed.
"""

#: The pending-action kind of a bill draft (actions/pending.py).
KIND = "purchase_bill"
