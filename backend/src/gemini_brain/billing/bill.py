"""
bill.py — The files_draft_bill tool: prepare a draft supplier bill from a file in SharePoint, OneDrive or Google Drive.

The model names the file. Code then:
  1. reads the file through the chat file reader and refuses what is not a bill (statements, credit notes, no number),
  2. checks the books for the same bill and stops there when it is already booked,
  3. finds the supplier among the organization's suppliers (by tax number, then by name) or returns the candidates,
  4. builds the lines and VAT from the file's own figures and refuses when they do not add up to the file's total,
  5. stores the Accutax payload as a pending action and shows a card (invoicing/blocks.py).

Nothing is written to Accutax by this tool: the person saves the draft with the card's button (invoicing/confirm.py).
The model gets a short summary, never the payload. The file in the store is never changed.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from gemini_brain.accutax_api.client import AccutaxApiError, client_for
from gemini_brain.actions import audit as action_audit
from gemini_brain.actions import pending
from gemini_brain.billing import KIND
from gemini_brain.config.settings import settings
from gemini_brain.files import actions_tool, bills, reading
from gemini_brain.invoicing import lookups, totals
from gemini_brain.semantic import periods
from gemini_brain.semantic.catalog import ToolInputError
from gemini_brain.uploads.extract import BILL_TYPES
from gemini_brain.vat_review import duplicates
from gemini_brain.vat_review.scan import scan_bills

#: The contact type of suppliers in Accutax (customers are 4, see invoicing/lookups.py).
SUPPLIER_TYPE_ID = 5
#: Rounding allowed between the file's lines and its own total.
TOLERANCE = 0.05
MAX_LINES = 50
PLACEHOLDER_NUMBER = "IMPORTED-LINE"  # the shared item Accutax's inbox puts unmatched lines on

NAME = "files_draft_bill"
SPEC = {"toolSpec": {
    "name": NAME,
    "description": (
        "Prepare a draft supplier bill from a bill file in the person's connected SharePoint, OneDrive or Google "
        "Drive. Code reads the file, checks the books for the same bill, finds the supplier, and works out the lines "
        "and VAT from the file's own figures; a card lets the person save it as a draft. Nothing is saved by this "
        "call, and the file is never changed. Give the file_id of one bill. It stops with a reason when the bill is "
        "already in the books, the supplier is not found, or the figures do not add up."),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "store": {"type": "string", "enum": list(actions_tool.STORES), "description": "Which store the file is in."},
            "file_id": {"type": "string", "description": "The bill's file_id from a search or folder listing."},
            "organization_id": {"type": "integer",
                                "description": "The organization the bill is for. Required when several are selected."},
            "supplier_id": {"type": "integer",
                            "description": "Only an id this tool returned as a candidate, once the person picked it."},
        },
        "required": ["store", "file_id"],
    }},
}}

SAVE_NOTE = ("A card with this draft bill and a Save as draft button is shown under your answer. Nothing is saved in "
             "Accutax until the person clicks it: never say it is saved, posted or paid.")


def _digits(text: Any) -> str:
    return re.sub(r"\D", "", str(text or ""))


def _iso(day: dt.date) -> str:
    return dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).isoformat().replace("+00:00", ".000Z")


def _day(value: Any) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _num(value: Any) -> Optional[float]:
    return round(float(value), 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


# ── suppliers, items, rates ──────────────────────────────────────────────────────────────────

def suppliers(client: Any, user_id: int) -> List[lookups.Customer]:
    data = lookups.unwrap(client.get("contact/list_filter", {
        "contact_type_id": str(SUPPLIER_TYPE_ID), "page": 1, "pageSize": lookups.MAX_CUSTOMERS,
        "organization_id": client.organization_id, "user_id": str(user_id)}))
    return [c for c in (lookups._customer(r) for r in lookups._rows(data)) if c is not None]


def match_supplier(fields: Dict[str, Any], pool: List[lookups.Customer], supplier_id: Optional[int]) -> lookups.CustomerMatch:
    """By id (a candidate the person picked), else the one supplier with the file's tax number, else by name."""
    if supplier_id is not None:
        return lookups.match_customer("", pool, supplier_id)
    trn = _digits(fields.get("vendor_tax_id"))
    if trn:
        hits = [c for c in pool if _digits(c.trn) == trn]
        if len(hits) == 1:
            return lookups.CustomerMatch(hits[0])
    return lookups.match_customer(str(fields.get("vendor_name") or ""), pool)


def _items(client: Any, user_id: int) -> List[Dict[str, Any]]:
    data = lookups.unwrap(client.get("item/list", {"organization_id": client.organization_id, "user_id": str(user_id),
                                                   "page": 1, "pageSize": lookups.MAX_ITEMS}))
    return [r for r in lookups._rows(data) if r.get("id") is not None]


def _item_for(description: str, rows: List[Dict[str, Any]]) -> Tuple[Optional[int], bool]:
    """(item id, placeholder?): an item whose name is exactly the description, else the shared placeholder item."""
    want = lookups._norm(description)
    exact = [r for r in rows if want and lookups._norm(r.get("name") or r.get("description")) == want]
    if len(exact) == 1:
        return int(exact[0]["id"]), False
    for r in rows:
        if str(r.get("number") or "").upper() == PLACEHOLDER_NUMBER:
            return int(r["id"]), True
    return None, True


def purchase_rate(rates: List[lookups.TaxRate], percent: float, zero: bool) -> Tuple[Optional[lookups.TaxRate], bool]:
    """(rate, exact): the purchase rate for this percent; a sales rate of the same percent when no purchase one exists."""
    if zero:
        pool = [r for r in rates if r.tax_type == "zero_rated"]
    else:
        pool = [r for r in rates if r.tax_type == "standard" and abs(r.rate - percent) < 0.01]
    buy = [r for r in pool if r.rate_type == "purchase"]
    if buy:
        return (next((r for r in buy if r.is_default), None) or buy[0]), True
    return (pool[0], False) if pool else (None, False)


# ── lines and totals (pure) ──────────────────────────────────────────────────────────────────

def build_lines(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The bill's lines from the file's own figures: {"lines": [{description, quantity, unit_cost, net, tax}], "mode",
    "net", "tax", "total", "warnings"}, or {"error": why}. The file's lines are used when they add up to its subtotal;
    otherwise one line carries the whole bill. VAT is the file's VAT, split over the lines in proportion to their net."""
    fields = entry.get("fields") or {}
    net = bills.file_net(fields)
    tax, total = _num(fields.get("tax_total")), _num(fields.get("grand_total"))
    if net is None:
        return {"error": "The bill's amounts could not be read (no subtotal, or no total and VAT)."}
    warnings: List[str] = []
    if tax is None:
        tax = round(total - net, 2) if total is not None else 0.0
        warnings.append("The file shows no VAT amount: VAT is taken as the difference between its total and subtotal."
                        if total is not None else "The file shows no VAT amount: the bill is drafted with no VAT.")
    rows, mode = [], "lines"
    raw = entry.get("items") or []
    if raw and (entry.get("items_total") or len(raw)) == len(raw) and len(raw) <= MAX_LINES:
        for r in raw:
            qty, rate, amount = _num(r.get("quantity")), _num(r.get("rate")), _num(r.get("amount"))
            line_net = amount if amount is not None else (round(qty * rate, 2) if qty is not None and rate is not None else None)
            if line_net is None:
                rows = []
                break
            q = qty if qty and qty > 0 else 1.0
            rows.append({"description": str(r.get("description") or "").strip()[:500] or "Product/Service",
                         "quantity": q, "unit_cost": round(line_net / q, 4), "net": line_net})
        if rows and abs(round(sum(r["net"] for r in rows), 2) - net) > TOLERANCE:
            rows = []
    if not rows:
        mode = "single_line"
        who = str(fields.get("vendor_name") or "supplier").strip()
        rows = [{"description": f"{who} bill {fields.get('document_number') or ''}".strip()[:500], "quantity": 1.0,
                 "unit_cost": net, "net": net}]
        if raw:
            warnings.append("The file's own lines did not add up to its subtotal, so the bill is one line with the "
                            "whole amount: split it when you open the draft.")
        else:
            warnings.append("No lines could be read from the file, so the bill is one line with the whole amount.")
    nets = round(sum(r["net"] for r in rows), 2)
    spent = 0.0
    for i, r in enumerate(rows):
        r["tax"] = round(tax - spent, 2) if i == len(rows) - 1 else totals.round2(tax * r["net"] / nets) if nets else 0.0
        spent = round(spent + r["tax"], 2)
    grand = round(nets + tax, 2)
    if total is not None and abs(grand - total) > TOLERANCE:
        return {"error": f"The file's figures do not add up: subtotal {nets:,.2f} + VAT {tax:,.2f} is {grand:,.2f}, "
                         f"but the file's total is {total:,.2f}."}
    return {"lines": rows, "mode": mode, "net": nets, "tax": tax, "total": grand, "warnings": warnings}


def percent_of(fields: Dict[str, Any], net: float, tax: float) -> float:
    shown = _num(fields.get("tax_rate_percent"))
    if shown is not None:
        return shown
    return round(tax / net * 100, 2) if net else 0.0


# ── payload and card ─────────────────────────────────────────────────────────────────────────

def payload_of(user_id: int, org: int, supplier_id: int, fields: Dict[str, Any], built: Dict[str, Any],
               item_ids: List[Optional[int]], rate: Optional[lookups.TaxRate], source: str) -> Dict[str, Any]:
    """POST expense/create as the inbox and e-invoice drafts make it: a draft BILL with net line amounts and the VAT apart."""
    day, due = _day(fields.get("date")), _day(fields.get("due_date"))
    currency = str(fields.get("currency") or "").upper()
    body: Dict[str, Any] = {
        "expense_type": "BILL", "user_id": int(user_id), "organization_id": int(org), "contact_id": int(supplier_id),
        "is_draft": True, "receipt_number": str(fields.get("document_number") or "").strip(),
        "amounts_are": "exclusive",
        "additional_notes": f"Prepared by the assistant from {source}. Check the lines and VAT before posting.",
        "attachments": [],
        "items": [{
            "items_id": item_ids[i], "description": r["description"], "account_id": None, "quantity": r["quantity"],
            "unit_cost": r["unit_cost"], "line_amount": r["net"], "discount_percent": 0, "discount_amount": 0,
            "tax_rate_id": rate.id if rate else None, "tax_amount": r["tax"],
        } for i, r in enumerate(built["lines"])],
    }
    if day:
        body["reception_date"] = _iso(day)
    if due:
        body["due_date"] = _iso(due)
    if currency and currency != "AED":
        body["currency_code"] = currency
    return body


def view_of(org_info: Dict[str, Any], supplier: lookups.Customer, fields: Dict[str, Any], built: Dict[str, Any],
            rate: Optional[lookups.TaxRate], item_names: List[Optional[str]], source: str,
            warnings: List[str]) -> Dict[str, Any]:
    """What the card shows (the sales-document card, with supplier wording). Built in code; the model never writes it."""
    shown = [{
        "description": r["description"], "item": item_names[i], "quantity": r["quantity"],
        "unit_price": totals.money(r["unit_cost"]), "discount": "", "vat": rate.label if rate else "No VAT rate",
        "vat_name": rate.name if rate else "", "vat_amount": totals.money(r["tax"]),
        "line_total": totals.money(round(r["net"] + r["tax"], 2)),
    } for i, r in enumerate(built["lines"])]
    return {
        "document_type": "BILL", "document_label": "Bill", "party_label": "Supplier", "number_label": "Bill no. ",
        "customer": {"id": supplier.id, "name": supplier.label, "trn": supplier.trn, "email": supplier.email},
        "currency": str(fields.get("currency") or "AED").upper(), "number": str(fields.get("document_number") or ""),
        "date": str(fields.get("date") or "")[:10], "due_date": str(fields.get("due_date") or "")[:10],
        "due_label": "Due", "notes": f"From {source}", "lines": shown,
        "subtotal": totals.money(built["net"]), "vat": totals.money(built["tax"]), "total": totals.money(built["total"]),
        "warnings": warnings, "organization": org_info, "source": source,
    }


# ── the tool ─────────────────────────────────────────────────────────────────────────────────

def _refuse(status: str, note: str, **more: Any) -> Dict[str, Any]:
    return {"status": status, "note": f"{note} Nothing was prepared.", **more}


def run(params: Dict[str, Any], ctx: Any) -> Dict[str, Any]:
    store = params.get("store")
    if store not in actions_tool._stores_for(ctx):
        raise ToolInputError(f"store must be one of {actions_tool._stores_for(ctx)}")
    short = str(params.get("file_id") or "").strip()
    if not short:
        raise ToolInputError("Give the bill's file_id from a search or folder listing.")
    supplier_id = params.get("supplier_id")
    try:
        supplier_id = int(supplier_id) if supplier_id not in (None, "") else None
    except (TypeError, ValueError):
        raise ToolInputError("supplier_id must be an id") from None
    from gemini_brain.invoicing.draft import _organization, org_info

    org = _organization(params, ctx)
    _, fetch, st = actions_tool._module(store)
    entry = reading.read_files({"file_ids": [short]}, ctx, st.ids, fetch.download)
    if entry.get("files"):
        entry = entry["files"][0]
    fields = entry.get("fields") or {}
    name = entry.get("filename") or "the file"
    if not entry.get("read"):
        return _refuse("not_read", entry.get("note") or f"{name} could not be read.")
    if fields.get("document_type") not in BILL_TYPES:
        kind = str(fields.get("document_type") or "other").replace("_", " ")
        return _refuse("not_a_bill", f"{name} reads as a {kind}, not a supplier bill.")
    if fields.get("original_invoice_reference"):
        return _refuse("credit_note", f"{name} is a credit note. Credit notes are not drafted from files yet.")
    if not str(fields.get("document_number") or "").strip():
        return _refuse("no_number", f"{name} shows no bill number. Ask the person for it, or enter the bill in Accutax.")
    built = build_lines(entry)
    if "error" in built:
        return _refuse("totals_differ" if "do not add up" in built["error"] else "amounts_unreadable", built["error"])

    today = periods.today_in(settings.report_timezone)
    day = _day(fields.get("date")) or today
    scan = scan_bills(org, day - dt.timedelta(days=60), min(day + dt.timedelta(days=60), today),
                      subject=ctx.subject, deadline=ctx.call_deadline())
    verdict = bills.judge([entry], scan.bills)[0]
    if verdict["verdict"] in ("booked", "different", "duplicate_in_books"):
        return _refuse("already_in_books", "A bill matching this file is already in the books.",
                       match=verdict.get("books"), reasons=verdict.get("reasons"))
    books_warning = (["The books could not be listed in full, so a duplicate could not be ruled out: check before saving."]
                     if not scan.complete else [])

    earlier = pending.latest_in_chat((KIND,), user_id=ctx.user_id, organization_id=org, session_id=ctx.session_id,
                                     statuses=(pending.PENDING, pending.DONE))
    number = str(fields.get("document_number")).strip()
    replaces = None
    if earlier is not None and (earlier.payload or {}).get("receipt_number") == number:
        if earlier.status == pending.DONE:
            return _refuse("already_saved", f"Bill {number} was already saved as a draft in this chat.")
        replaces = earlier.id

    with client_for(ctx.accutax, org) as client:
        try:
            pool = suppliers(client, ctx.user_id)
            match = match_supplier(fields, pool, supplier_id)
            if match.found is None:
                return _no_supplier(fields, match, supplier_id)
            rows = _items(client, ctx.user_id)
            rates = lookups.tax_rates(client, ctx.user_id)
        except AccutaxApiError as e:
            return {"status": "accutax_error", "error_kind": e.kind, "note": f"{e.user_message} Nothing was prepared."}
    supplier = match.found

    warnings = list(built["warnings"]) + books_warning
    percent = percent_of(fields, built["net"], built["tax"])
    zero = built["tax"] == 0
    rate, exact = purchase_rate(rates, percent, zero)
    if rate is None:
        warnings.append(f"No {'zero-rated' if zero else f'{percent:g}%'} tax rate is set up in Accutax: the lines have no "
                        "VAT rate. The VAT amount is kept. Choose the rate when you open the draft.")
    elif not exact:
        warnings.append(f"No purchase tax rate of {rate.label} exists; a sales rate was used. Check it on the draft.")
    item_ids, item_names, placeholder, missing_item = [], [], False, False
    for r in built["lines"]:
        item_id, is_placeholder = _item_for(r["description"], rows)
        item_ids.append(item_id)
        item_names.append(None if is_placeholder else r["description"])
        placeholder = placeholder or (is_placeholder and item_id is not None)
        missing_item = missing_item or item_id is None
    if placeholder:
        warnings.append("Lines with no matching item are on the shared 'Imported document line' item: pick the right item when you open the draft.")
    if missing_item:
        warnings.append("Accutax may ask for an item on each line: choose it when you open the draft.")
    if str(fields.get("vendor_name") or "") and lookups._norm(supplier.label) != lookups._norm(fields.get("vendor_name")):
        warnings.append(f"The file names the supplier as '{fields.get('vendor_name')}'; it is drafted under {supplier.label}.")

    source = f"{name} ({actions_tool.STORE_WORDS[store]})"
    payload = payload_of(ctx.user_id, org, supplier.id, fields, built, item_ids, rate, source)
    view = view_of(org_info(ctx, org), supplier, fields, built, rate, item_names, source, warnings)
    action = pending.create(KIND, user_id=ctx.user_id, organization_id=org, session_id=ctx.session_id,
                            payload=payload, view=view)
    action_audit.step("prepared", action_id=action.id, kind=KIND, user_id=ctx.user_id, organization_id=org,
                      session_id=ctx.session_id, payload=payload, document_type="BILL", lines=len(built["lines"]),
                      replaces=replaces)
    if replaces:
        try:
            pending.discard(replaces, user_id=ctx.user_id)
        except pending.ActionStateError:
            pass
    from gemini_brain.invoicing.blocks import card
    ctx.cards.append(card(action))
    return {
        "status": "draft_ready", "draft_id": action.id, "supplier": supplier.label, "bill_number": number,
        "currency": view["currency"], "date": view["date"] or None, "due_date": view["due_date"] or None,
        "lines": [{"description": r["description"], "quantity": r["quantity"], "net": totals.money(r["net"]),
                   "vat": totals.money(r["tax"])} for r in built["lines"]],
        "subtotal": view["subtotal"], "vat": view["vat"], "total": view["total"], "lines_from": built["mode"],
        "warnings": warnings, "note": SAVE_NOTE,
    }


def _no_supplier(fields: Dict[str, Any], match: lookups.CustomerMatch, supplier_id: Optional[int]) -> Dict[str, Any]:
    if supplier_id is not None:
        raise ToolInputError("supplier_id is not a supplier of this organization")
    asked = str(fields.get("vendor_name") or "").strip()
    if match.candidates:
        return {"status": "choose_supplier", "asked": asked,
                "candidates": [{"supplier_id": c.id, "name": c.label} for c in match.candidates],
                "note": ("Several suppliers could be meant. List these names and ask which one; then call again with its "
                         "supplier_id. Never pick one yourself. Nothing was prepared.")}
    return _refuse("supplier_not_found",
                   f"No supplier of this organization matches '{asked or 'the name on the bill'}' or its tax number. Ask the "
                   "person to add the supplier in Accutax first, then try again.", asked=asked)
