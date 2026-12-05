"""The Stripe requests behind one answer (verify, history, merchant lookup), for the screen that shows
them: `stripe_calls` (docs/stripe.md, "The Stripe calls behind verify").

`recording(mode)` collects every call the Stripe client makes while it is open (StripeClient._trace adds
them); `step(label)` names the calls made inside it in plain words. Outside a recording, nothing is kept.
Each entry: {step, method, path, params, status, ms, response, dashboard_url, mode}. `params` is the query
(GET) or the form body (POST) as a dict, `response` is Stripe's answer trimmed to the fields that matter.
No credential: the key is only ever in the Authorization header, never recorded, and every entry passes
`leash.redact.scrub` with the key as a known secret."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from leash.redact import scrub

LIST_ROWS = 3  # rows of a list or search answer shown; `count` says how many Stripe returned


@dataclass
class Recorder:
    mode: str  # "live" | "sim"
    calls: list[dict[str, Any]] = field(default_factory=list)
    label: str | None = None


_CURRENT: ContextVar[Recorder | None] = ContextVar("leash_stripe_calls", default=None)


@contextmanager
def recording(mode: str) -> Iterator[list[dict[str, Any]]]:
    rec = Recorder(mode)
    token = _CURRENT.set(rec)
    try:
        yield rec.calls
    finally:
        _CURRENT.reset(token)


@contextmanager
def step(label: str) -> Iterator[None]:
    rec = _CURRENT.get()
    if rec is None:
        yield
        return
    before, rec.label = rec.label, label
    try:
        yield
    finally:
        rec.label = before


def record(method: str, path: str, params: Sequence[tuple[str, str]], status: int | None, body: Any, *,
           sent_at: float, dashboard: Callable[[str], str | None], secrets: Sequence[str] = ()) -> None:
    rec = _CURRENT.get()
    if rec is None:
        return
    body = body if isinstance(body, dict) else {}
    obj = body.get("id") if isinstance(body.get("id"), str) else None
    rec.calls.append(scrub({
        "step": rec.label or f"{method} {path}",
        "method": method,
        "path": path,
        "params": _params(params),
        "status": status,
        "ms": max(0, round((time.monotonic() - sent_at) * 1000)),
        "response": trim(body) if status is not None else None,
        "dashboard_url": dashboard(obj) if obj else None,
        "mode": rec.mode,
    }, tuple(secrets)))


def _params(encoded: Sequence[tuple[str, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in encoded:
        if k in out:  # a repeated key (a[]=x&a[]=y): every value, in order
            out[k] = [*out[k], v] if isinstance(out[k], list) else [out[k], v]
        else:
            out[k] = v
    return out


def trim(body: dict[str, Any]) -> dict[str, Any]:
    """Stripe's answer, only the fields a person checks."""
    if isinstance(body.get("error"), dict):
        e = body["error"]
        return {"error": {k: e.get(k) for k in ("type", "code", "message", "param") if e.get(k)}}
    kind = body.get("object")
    if kind in ("list", "search_result"):
        rows = body.get("data") or []
        out = {"object": kind, "count": len(rows), "has_more": bool(body.get("has_more")),
               "data": [trim(r) for r in rows[:LIST_ROWS] if isinstance(r, dict)]}
        if kind == "search_result":
            out["next_page"] = body.get("next_page")
        return out
    if kind == "customer":
        return {"id": body.get("id"), "object": kind, "name": body.get("name"), "email": body.get("email")}
    if kind == "funding_instructions":
        bt = body.get("bank_transfer") or {}
        first = next(iter(bt.get("financial_addresses") or []), {}) or {}
        return {"object": kind, "currency": body.get("currency"), "bank_transfer": {
            "type": bt.get("type"), "country": bt.get("country"),
            "financial_addresses": [{"type": first.get("type"), "iban": {
                k: (first.get("iban") or {}).get(k) for k in ("iban", "bic", "account_holder_name", "country")}}]
            if first else []}}
    if kind == "payment_intent":
        meta = body.get("metadata") or {}
        return {"id": body.get("id"), "object": kind, "status": body.get("status"), "amount": body.get("amount"),
                "currency": body.get("currency"), "created": body.get("created"), "description": body.get("description"),
                "metadata": {k: v for k, v in meta.items() if k.startswith("leash_")}}
    if kind == "customer_cash_balance_transaction":
        return {k: body.get(k) for k in ("id", "object", "type", "net_amount", "currency", "customer")}
    return {k: body.get(k) for k in ("id", "object", "status") if body.get(k) is not None}
