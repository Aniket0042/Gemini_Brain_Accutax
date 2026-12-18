"""
glance_routes.py — "Books at a glance" for the chat home: cash, overdue invoices and bills, and the last VAT return.

The figures come from the agent's own data tools (semantic/cash_forecast.py and vat_return/tool.py), so they match
what a chat answer would say. No model is called and no credits are charged. Organizations go through the same gate
as a question (authorize_org_scope). Results are kept for a few minutes per person and selection, because the chat
home asks for them every time it opens.
"""
from __future__ import annotations

import concurrent.futures
import contextvars
import logging
import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from gemini_brain.api.auth import CurrentUser, authorize_org_scope, get_current_user

logger = logging.getLogger("gemini_brain.api.glance")

router = APIRouter(prefix="/api/v1/glance", tags=["Chat home"])

#: How long one person's figures for one selection are reused.
CACHE_SECONDS = 300
#: Longest either data tool may run.
DEADLINE_SECONDS = 25.0

_cache: Dict[tuple, tuple] = {}
_lock = threading.Lock()


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)


def _cash(orgs: List[int], subject: str) -> List[Dict[str, Any]]:
    from gemini_brain.semantic import cash_forecast
    out = cash_forecast.run({"weeks": 1}, organization_ids=orgs, subject=subject,
                            deadline=time.monotonic() + DEADLINE_SECONDS)
    return out.get("organizations") or []


def _vat(orgs: List[int], subject: str) -> List[Dict[str, Any]]:
    from gemini_brain.vat_return import tool as vat_tool
    out = vat_tool.run({"which": "last"}, organization_ids=orgs, subject=subject,
                       deadline=time.monotonic() + DEADLINE_SECONDS)
    return out.get("organizations") or []


def _query_metrics(params: Dict[str, Any], orgs: List[int], subject: str) -> List[Dict[str, Any]]:
    from gemini_brain.semantic import query_metrics
    out = query_metrics.run(params, organization_ids=orgs, subject=subject, deadline=time.monotonic() + DEADLINE_SECONDS)
    return out.get("rows") or []


def _uncategorized(orgs: List[int], subject: str) -> List[Dict[str, Any]]:
    """Bank accounts with bank-feed transactions not yet categorized (the ones still to reconcile)."""
    return _query_metrics({"view": "bank_accounts", "measures": ["bank_accounts.uncategorized_transactions"],
                           "group_by": ["bank_accounts.account_name", "bank_accounts.bank_name"], "limit": 100},
                          orgs, subject)


def _sum(rows: List[Dict[str, Any]], key: str) -> Optional[str]:
    return str(sum((_dec(r.get(key)) for r in rows), Decimal(0))) if rows else None


def build(orgs: List[int], subject: str) -> Dict[str, Any]:
    """The glance for these organizations. Each part is None when its tool failed; `errors` says which."""
    errors: List[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {name: pool.submit(contextvars.copy_context().run, fn, orgs, subject)
                for name, fn in (("cash", _cash), ("vat", _vat), ("reconcile", _uncategorized))}
        results: Dict[str, Any] = {}
        for name, job in jobs.items():
            try:
                results[name] = job.result(timeout=DEADLINE_SECONDS + 5)
            except Exception as e:  # noqa: BLE001 - one missing part must not hide the others
                logger.warning("glance %s failed for %s: %s", name, orgs, e)
                errors.append(name)
                results[name] = None

    cash_rows = results["cash"] or []
    currencies = sorted({str(r.get("currency") or "") for r in cash_rows if r.get("currency")})
    single_currency = len(currencies) <= 1
    cash = None
    if results["cash"] is not None:
        # Amounts in different currencies are never added together: then each organization is listed on its own.
        cash = {
            "currency": currencies[0] if currencies else None,
            "mixed_currencies": not single_currency,
            "cash": _sum(cash_rows, "opening_cash") if single_currency else None,
            "overdue_receivables": _sum(cash_rows, "overdue_receivables") if single_currency else None,
            "overdue_payables": _sum(cash_rows, "overdue_payables") if single_currency else None,
            "organizations": [{"organization_id": r.get("organization_id"), "name": r.get("organization_name"),
                               "currency": r.get("currency"), "cash": r.get("opening_cash"),
                               "overdue_receivables": r.get("overdue_receivables"),
                               "overdue_payables": r.get("overdue_payables")} for r in cash_rows],
        }

    vat = None
    if results["vat"] is not None:
        vat_rows = results["vat"]
        vat = {
            "net_vat_payable": str(sum((_dec(r.get("net_vat_payable")) for r in vat_rows), Decimal(0))),
            "organizations": [{"organization_id": r.get("organization_id"),
                               "net_vat_payable": r.get("net_vat_payable"), "position": r.get("position"),
                               "period": r.get("period"), "due_date": r.get("due_date"),
                               "days_to_due": r.get("days_to_due")} for r in vat_rows],
        }
        dues = [r for r in vat_rows if r.get("due_date")]
        if dues:
            first = min(dues, key=lambda r: r["due_date"])
            vat.update(period=first.get("period"), due_date=first["due_date"], days_to_due=first.get("days_to_due"))

    reconcile = None
    if results["reconcile"] is not None:
        per = [(r.get("bank_accounts.bank_name") or "", r.get("bank_accounts.account_name") or "",
                int(_dec(r.get("bank_accounts.uncategorized_transactions")))) for r in results["reconcile"]]
        per = [p for p in per if p[2] > 0]
        reconcile = {"count": sum(p[2] for p in per), "accounts": len(per),
                     "bank": per[0][0] if len({p[0] for p in per}) == 1 and per else None}

    return {"organization_ids": orgs, "cash": cash, "vat": vat, "reconcile": reconcile, "errors": errors,
            "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


@router.get("", summary="Cash, overdue invoices and bills, and the last VAT return for the chosen organizations")
def glance(
    organization_ids: List[int] = Query(default=[], description="The chosen organizations; omitted: the first one."),
    refresh: bool = Query(default=False, description="Skip the few-minute cache."),
    current_user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    from gemini_brain.config.settings import settings
    orgs = authorize_org_scope(organization_ids, current_user, action="glance")
    orgs = orgs or [int(o) for o in (current_user.allowed_org_ids or [])[:1]]
    if not orgs:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No organization is available for this account.")
    if len(orgs) > max(1, settings.max_orgs_per_query):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Too many organizations chosen.")
    current_user.ensure_current_scope(orgs)

    key = (int(current_user.user_id), tuple(sorted(orgs)))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and not refresh and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    body = build(orgs, f"glance:{current_user.user_id}")
    if not body["errors"]:
        with _lock:
            _cache[key] = (now, body)
            for stale in [k for k, (t, _) in _cache.items() if now - t >= CACHE_SECONDS]:
                _cache.pop(stale, None)
    return body


# ── "Behind this answer": the records under one figure ───────────────────────

DETAIL_LIMIT = 100
KINDS = ("cash", "ar", "ap", "reconcile", "vat")


def _scoped(organization_ids: List[int], current_user: CurrentUser, action: str) -> List[int]:
    from gemini_brain.config.settings import settings
    orgs = authorize_org_scope(organization_ids, current_user, action=action)
    orgs = orgs or [int(o) for o in (current_user.allowed_org_ids or [])[:1]]
    if not orgs:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No organization is available for this account.")
    if len(orgs) > max(1, settings.max_orgs_per_query):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Too many organizations chosen.")
    current_user.ensure_current_scope(orgs)
    return orgs


def _label(row: Dict[str, Any], names: bool, *parts: str) -> str:
    text = " · ".join(str(row.get(p)) for p in parts if row.get(p))
    org = row.get("organization_name") or row.get("organization_id")
    return f"{org} · {text}" if names and org else text


def _open_documents(kind: str, orgs: List[int], subject: str) -> Dict[str, Any]:
    from gemini_brain.semantic import list_documents
    ar = kind == "ar"
    view = "receivables" if ar else "payables"
    params = {"type": "open_receivables" if ar else "open_payables", "limit": DETAIL_LIMIT,
              "order": {"by": "amount", "direction": "desc"},
              "filters": [{"member": f"{view}.days_overdue", "operator": "gt", "values": ["0"]}]}
    try:
        out = list_documents.run(params, organization_ids=orgs, subject=subject, deadline=time.monotonic() + DEADLINE_SECONDS)
    except Exception as e:  # noqa: BLE001 - without the filter the overdue ones are picked out below
        logger.info("glance overdue filter not accepted (%s); listing open documents instead", e)
        params.pop("filters")
        out = list_documents.run(params, organization_ids=orgs, subject=subject, deadline=time.monotonic() + DEADLINE_SECONDS)
    party = "customer_name" if ar else "vendor_name"
    rows = [r for r in out.get("rows") or [] if _dec(r.get("days_overdue")) > 0]
    names = len(orgs) > 1
    currencies = sorted({r.get("currency") for r in rows if r.get("currency")})
    total = sum((_dec(r.get("outstanding")) for r in rows), Decimal(0))
    truncated = len(out.get("rows") or []) >= DETAIL_LIMIT
    note = None
    if truncated and len(currencies) <= 1:
        # The list holds only the largest documents: the total is the whole overdue amount, as the figure above says.
        try:
            whole = _sum(_cash(orgs, subject), "overdue_receivables" if ar else "overdue_payables")
            if whole is not None:
                total = _dec(whole)
                note = f"Showing the {len(rows)} largest. The total covers every overdue {'invoice' if ar else 'bill'}."
        except Exception as e:  # noqa: BLE001 - the listed sum is still shown, flagged as partial
            logger.warning("glance whole overdue total failed: %s", e)
            note = f"Showing the {len(rows)} largest; there are more."
    return {
        "title": "Overdue invoices" if ar else "Overdue bills",
        "currency": currencies[0] if len(currencies) == 1 else None,
        "total": str(total) if len(currencies) <= 1 else None, "total_label": "Total overdue",
        "note": note,
        "columns": [{"key": "number", "label": "Invoice" if ar else "Bill"},
                    {"key": "party", "label": "Customer" if ar else "Supplier"},
                    {"key": "amount", "label": "Amount", "align": "right"},
                    {"key": "late", "label": "Late"}],
        "rows": [{"number": r.get("document_number") or "", "party": _label(r, names, party),
                  "amount": r.get("outstanding"), "currency": r.get("currency"),
                  "late": f"{int(_dec(r.get('days_overdue')))} days"} for r in rows],
        "truncated": False,
    }


def _cash_detail(orgs: List[int], subject: str) -> Dict[str, Any]:
    rows = _query_metrics({"view": "balance_sheet", "measures": ["balance_sheet.cash_and_bank"],
                           "group_by": ["balance_sheet.account_name"], "limit": DETAIL_LIMIT,
                           "order": {"member": "balance_sheet.cash_and_bank", "direction": "desc"}}, orgs, subject)
    rows = [r for r in rows if abs(_dec(r.get("balance_sheet.cash_and_bank"))) >= Decimal("0.005")]
    names = len(orgs) > 1
    currencies = sorted({r.get("balance_sheet.currency") for r in rows if r.get("balance_sheet.currency")})
    total = sum((_dec(r.get("balance_sheet.cash_and_bank")) for r in rows), Decimal(0))
    return {
        "title": "Cash in bank", "currency": currencies[0] if len(currencies) == 1 else None,
        "total": str(total) if len(currencies) <= 1 else None, "total_label": "Total cash",
        "columns": [{"key": "account", "label": "Account"}, {"key": "amount", "label": "Balance", "align": "right"}],
        "rows": [{"account": _label({"organization_name": r.get("balance_sheet.organization_name"),
                                     "a": r.get("balance_sheet.account_name")}, names, "a"),
                  "amount": r.get("balance_sheet.cash_and_bank"), "currency": r.get("balance_sheet.currency")}
                 for r in rows],
        "truncated": len(rows) >= DETAIL_LIMIT,
    }


def _reconcile_detail(orgs: List[int], subject: str) -> Dict[str, Any]:
    rows = [r for r in _uncategorized(orgs, subject) if _dec(r.get("bank_accounts.uncategorized_transactions")) > 0]
    names = len(orgs) > 1
    return {
        "title": "To reconcile", "currency": None, "total": str(sum((_dec(r.get("bank_accounts.uncategorized_transactions")) for r in rows), Decimal(0))),
        "total_label": "Not yet categorized", "total_is_count": True,
        "columns": [{"key": "account", "label": "Bank account"}, {"key": "count", "label": "To categorize", "align": "right"}],
        "rows": [{"account": _label({"organization_name": r.get("bank_accounts.organization_name"),
                                     "a": " · ".join(x for x in (r.get("bank_accounts.bank_name"), r.get("bank_accounts.account_name")) if x)},
                                    names, "a"),
                  "count": str(int(_dec(r.get("bank_accounts.uncategorized_transactions"))))} for r in rows],
        "truncated": False,
    }


def _vat_detail(orgs: List[int], subject: str) -> Dict[str, Any]:
    rows = _vat(orgs, subject)
    currency = None
    out_rows: List[Dict[str, Any]] = []
    for r in rows:
        prefix = f"{r.get('organization_id')} · " if len(orgs) > 1 else ""
        period = r.get("period") or {}
        for label, key in (("Output VAT (on sales)", "output_vat"), ("Input VAT (on purchases)", "input_vat"),
                           ("Net VAT payable", "net_vat_payable")):
            if r.get(key) is not None:
                out_rows.append({"item": prefix + label, "amount": str(r.get(key)),
                                 "when": f"{period.get('start', '')} to {period.get('end', '')}" if key == "output_vat" else ""})
    total = sum((_dec(r.get("net_vat_payable")) for r in rows), Decimal(0))
    return {
        "title": "VAT, last period", "currency": currency, "total": str(total), "total_label": "Net VAT payable",
        "columns": [{"key": "item", "label": "Box"}, {"key": "amount", "label": "Amount", "align": "right"}],
        "rows": out_rows, "truncated": False,
        "note": "These are the VAT figures on the documents in your books for the period, not a filed return.",
    }


@router.get("/detail", summary="The records behind one figure of the chat home")
def glance_detail(
    kind: str = Query(..., description="cash, ar, ap, reconcile or vat"),
    organization_ids: List[int] = Query(default=[]),
    current_user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    if kind not in KINDS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"kind must be one of {list(KINDS)}")
    orgs = _scoped(organization_ids, current_user, "glance.detail")
    key = (int(current_user.user_id), tuple(sorted(orgs)), kind)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    subject = f"glance:{current_user.user_id}"
    try:
        body = (_cash_detail(orgs, subject) if kind == "cash" else _reconcile_detail(orgs, subject) if kind == "reconcile"
                else _vat_detail(orgs, subject) if kind == "vat" else _open_documents(kind, orgs, subject))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - the panel shows "could not load", the log has the reason
        logger.warning("glance detail %s failed for %s: %s", kind, orgs, e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="The records could not be loaded just now.") from None
    body.update(kind=kind, organization_ids=orgs)
    with _lock:
        _cache[key] = (now, body)
    return body
