"""What happened behind one payment: the `trace` of a `payment` event in the run stream (docs/stripe.md).

The executor opens a `PaymentTrace` for each payment and makes it current while the payment runs. The bank
adapters and the Stripe client add the calls they make, as they make them, with `bank_call` and
`stripe_call`; outside a payment (approval, history, checkout pages) both are no-ops. Nothing here decides
anything: it only records. Every value passes `leash.redact.scrub` before it leaves `to_json`, so no
credential (DirectLogin token, password, consumer key, Stripe key) reaches the stream.

    trace = {
      "bank":   {"sent": bool, "call": {method, path, request, response, status} | None, "note": str,
                 "mode": "live" | "sim", "would_send": {method, path, request}  # only when not sent},
      "stripe": [{op, method, path, request_summary, response_summary, status, dashboard_url}],
      "log":    [{t, source, level, message, data?}],  # t: ms since the run started
    }
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from leash.redact import scrub

Source = Literal["agent", "leash", "stripe", "bank"]
Level = Literal["info", "warn", "block"]

SUMMARY_MAX = 240  # characters of a request/response summary; Stripe objects are long, the log line is not

_CURRENT: ContextVar[PaymentTrace | None] = ContextVar("leash_payment_trace", default=None)


def _ms(started: float, at: float | None = None) -> int:
    return max(0, int(((time.monotonic() if at is None else at) - started) * 1000))


@dataclass
class PaymentTrace:
    started: float  # time.monotonic() when the run started
    secrets: tuple[str, ...] = ()
    bank: dict[str, Any] = field(default_factory=lambda: {"sent": False, "call": None, "note": ""})
    stripe: list[dict[str, Any]] = field(default_factory=list)
    log: list[dict[str, Any]] = field(default_factory=list)

    def add(self, source: Source, level: Level, message: str, data: dict[str, Any] | None = None,
            at: float | None = None) -> None:
        entry: dict[str, Any] = {"t": _ms(self.started, at), "source": source, "level": level, "message": message}
        if data:
            entry["data"] = data
        self.log.append(entry)

    def not_sent(self, note: str, would_send: dict[str, Any] | None) -> None:
        self.bank = {"sent": False, "call": None, "note": note}
        if would_send is not None:
            self.bank["would_send"] = {k: would_send[k] for k in ("method", "path", "request")}

    def to_json(self) -> dict[str, Any]:
        self.log.sort(key=lambda e: e["t"])  # stable: entries at the same ms keep their order
        return scrub({"bank": self.bank, "stripe": self.stripe, "log": self.log}, self.secrets)


@contextmanager
def tracing(trace: PaymentTrace) -> Iterator[PaymentTrace]:
    token = _CURRENT.set(trace)
    try:
        yield trace
    finally:
        _CURRENT.reset(token)


def current() -> PaymentTrace | None:
    return _CURRENT.get()


# ------------------------------------------------------------------------------------------------ bank


def bank_call(method: str, path: str, request: Any, response: Any, status: int | None, *, mode: str,
              sent_at: float, note: str = "", secrets: Sequence[str] = ()) -> None:
    """The bank adapter sent the payment's request (exactly `request`, answered `response`)."""
    t = _CURRENT.get()
    if t is None:
        return
    call = scrub({"method": method, "path": path, "request": request, "response": response, "status": status},
                 tuple(secrets))
    t.bank = {"sent": True, "call": call, "note": note, "mode": mode}
    label = " (OBP simulator)" if mode == "sim" else ""
    t.add("bank", "info", f"Leash sends {method} {path}{label}", at=sent_at)
    ok = status is not None and 200 <= status < 300
    t.add("bank", "info" if ok else "block", f"Bank answered {status}: {_bank_answer(response)}")


def _bank_answer(response: Any) -> str:
    if not isinstance(response, dict):
        return str(response or "no body")[:SUMMARY_MAX]
    if response.get("message"):
        return str(response["message"])[:SUMMARY_MAX]
    if response.get("status"):
        ids = response.get("transaction_ids") or []
        return f"{response['status']}" + (f", transaction {ids[0]}" if ids and ids[0] else "")
    if response.get("counterparty_id"):
        return f"counterparty {response['counterparty_id']} created"
    return "ok"


# ---------------------------------------------------------------------------------------------- stripe

_OPS: list[tuple[str, re.Pattern[str], str]] = [
    ("GET", re.compile(r"^/v1/payment_intents/[^/]+$"), "payment_intent.retrieve"),
    ("POST", re.compile(r"^/v1/payment_intents/[^/]+/apply_customer_balance$"), "payment_intent.apply_customer_balance"),
    ("POST", re.compile(r"^/v1/test_helpers/customers/[^/]+/fund_cash_balance$"), "customer.fund_cash_balance"),
    ("POST", re.compile(r"^/v1/payment_intents/[^/]+$"), "payment_intent.update"),
    ("POST", re.compile(r"^/v1/payment_intents$"), "payment_intent.create"),
    ("GET", re.compile(r"^/v1/payment_intents$"), "payment_intent.list"),
]


def stripe_op(method: str, path: str) -> str:
    return next((op for m, rx, op in _OPS if m == method and rx.match(path)), f"{method} {path}")


def stripe_call(method: str, path: str, params: Sequence[tuple[str, str]], status: int | None, body: Any, *,
                sent_at: float, dashboard: Callable[[str], str | None], secrets: Sequence[str] = ()) -> None:
    """The Stripe client made one call (form-encoded `params`, answer `body`)."""
    t = _CURRENT.get()
    if t is None:
        return
    body = body if isinstance(body, dict) else {}
    op = stripe_op(method, path)
    obj = body.get("id") or ""
    if body.get("object") == "customer_cash_balance_transaction":
        obj = body.get("customer") or obj
    entry = {
        "op": op, "method": method, "path": path,
        "request_summary": ", ".join(f"{k}={v}" for k, v in params)[:SUMMARY_MAX] or "-",
        "response_summary": stripe_summary(status, body),
        "status": status,
        "dashboard_url": dashboard(obj) if isinstance(obj, str) and obj else None,
    }
    entry = scrub(entry, tuple(secrets))
    t.stripe.append(entry)
    ok = status is not None and status < 400
    t.add("stripe", "info" if ok else "warn", f"Stripe {op}: {entry['response_summary']}", at=sent_at)


def stripe_summary(status: int | None, body: dict[str, Any]) -> str:
    if status is None:
        return "no answer from Stripe"
    err = body.get("error")
    if isinstance(err, dict):
        return f"{status} {err.get('code') or err.get('type') or 'error'}: {err.get('message') or ''}".strip()[:SUMMARY_MAX]
    kind = body.get("object")
    if kind == "payment_intent":
        bits = [f"{body.get('id')} {body.get('status')}", _eur(body.get("amount"))]
        ins = ((body.get("next_action") or {}).get("display_bank_transfer_instructions")) or {}
        if ins.get("amount_remaining") is not None:
            bits.append(f"{_eur(ins['amount_remaining'])} remaining")
        return ", ".join(b for b in bits if b)[:SUMMARY_MAX]
    if kind == "customer_cash_balance_transaction":
        return f"{body.get('id')} {body.get('type')}, {_eur(body.get('net_amount'))} to {body.get('customer')}"[:SUMMARY_MAX]
    return " ".join(str(x) for x in (body.get("id"), body.get("status")) if x)[:SUMMARY_MAX] or f"HTTP {status}"


def _eur(cents: Any) -> str:
    if cents is None:
        return ""
    return f"€{(Decimal(int(cents)) / 100):,.2f}"
