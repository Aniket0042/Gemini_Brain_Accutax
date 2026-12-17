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


def _sum(rows: List[Dict[str, Any]], key: str) -> Optional[str]:
    return str(sum((_dec(r.get(key)) for r in rows), Decimal(0))) if rows else None


def build(orgs: List[int], subject: str) -> Dict[str, Any]:
    """The glance for these organizations. Each part is None when its tool failed; `errors` says which."""
    errors: List[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {name: pool.submit(contextvars.copy_context().run, fn, orgs, subject)
                for name, fn in (("cash", _cash), ("vat", _vat))}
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

    return {"organization_ids": orgs, "cash": cash, "vat": vat, "errors": errors,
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
