"""Your payment history with a merchant, read from Stripe: has Leash paid this merchant before, and where?

Before you approve a mandate, Leash reads your past payments to each merchant at Stripe and compares the
IBAN Stripe gives today with the IBAN your past payments went to. Three tiers:

- KNOWN: at least one succeeded payment, and the last one went to the IBAN Stripe gives today.
  Normal approval.
- NEW: no succeeded payment yet (or none that recorded its IBAN). Approval needs one extra, explicit
  confirmation of the merchant.
- CHANGED: Stripe now gives a different IBAN from the one your last payment went to. HOLD: approval needs
  an explicit override. "Bottega Rossi's IBAN changed since your last payment (IE..1174 -> IE..9999).
  This is how invoice fraud starts."

Where the IBAN of a past payment comes from: a succeeded customer_balance PaymentIntent does not expose it
(its charge shows `customer_balance: {}`, and a funded cash-balance transaction shows the *sender's*
`iban_last4`; checked live 2026-12-05). So Leash records it itself: every PaymentIntent it creates carries
`metadata[leash_payee_iban]`, the IBAN Stripe issued for that order, which is also the only IBAN a
settled payment can have gone to (rail.py settles only a bank payment to the merchant's Stripe IBAN).
Older payments without that key are counted but cannot vouch for an IBAN.

Stripe call: `GET /v1/payment_intents?customer=cus_..&limit=100` (newest first, paginated with
`starting_after`; there is no status filter, so `succeeded` is filtered here). The list endpoint is
strongly consistent, unlike search, so a payment made a minute ago already counts.

`assess()` is pure and deterministic; `read_payments()` does the I/O; `check()` is both.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from leash.stripe_rail.api import StripeClient, StripeError

Tier = Literal["KNOWN", "NEW", "CHANGED"]
IBAN_KEY = "leash_payee_iban"  # PaymentIntent metadata: the IBAN Stripe issued for this order
PAGE = 100  # Stripe's maximum page size for list endpoints
MAX_PAGES = 5  # at most 500 PaymentIntents per merchant: plenty for one user's history with one shop


def norm(iban: str | None) -> str:
    return (iban or "").replace(" ", "").upper()


def dots(iban: str | None) -> str:
    i = norm(iban)
    return f"{i[:2]}..{i[-4:]}" if len(i) > 6 else i


@dataclass(frozen=True)
class PastPayment:
    id: str
    amount: Decimal  # euros received
    created: datetime
    iban: str | None  # the IBAN it went to, when Leash recorded it


@dataclass(frozen=True)
class History:
    merchant_name: str
    current_iban: str  # what Stripe gives for the merchant today
    tier: Tier
    payments: int  # succeeded payments
    total: Decimal
    first: datetime | None
    last: datetime | None
    ibans: tuple[str, ...]  # distinct recorded IBANs, in order of first use
    last_iban: str | None  # the IBAN the most recent recorded payment went to
    unrecorded: int  # succeeded payments that did not record their IBAN
    line: str  # one plain sentence: what the history says
    hold_reason: str | None = None  # CHANGED: why Leash holds the mandate
    error: str | None = None  # Stripe could not be read: treated as NEW
    payment_ids: tuple[str, ...] = field(default=())

    @property
    def needs_confirmation(self) -> bool:
        """NEW: one extra, explicit confirmation of the merchant before approval."""
        return self.tier == "NEW"

    @property
    def needs_override(self) -> bool:
        """CHANGED: HOLD; approval only with an explicit override."""
        return self.tier == "CHANGED"

    def public(self) -> dict[str, Any]:
        """`your_history` in the verify response (docs/stripe.md)."""
        return {
            "tier": self.tier,
            "payments": self.payments,
            "first": self.first.isoformat() if self.first else None,
            "last": self.last.isoformat() if self.last else None,
            "total": f"{self.total:.2f}",
            "last_iban": self.last_iban,
            "ibans": list(self.ibans),
            "unrecorded": self.unrecorded,
            "summary": self.line,
            "error": self.error,
        }


def _eur(x: Decimal) -> str:
    return f"€{x:,.2f}"


def day(d: datetime) -> str:
    """ "5 Dec" (UTC)."""
    return f"{d.day} {d:%b}"


def _since(done: list[PastPayment]) -> str:
    """ "once, on 5 Dec" / "twice since 4 Dec" / "11 times since 4 Dec"."""
    n = len(done)
    if n == 1:
        return f"once, on {day(done[0].created)}"
    return f"{'twice' if n == 2 else f'{n} times'} since {day(done[0].created)}"


def assess(merchant_name: str, current_iban: str, payments: Iterable[PastPayment], error: str | None = None) -> History:
    """The tier for paying `merchant_name` at `current_iban`, given the user's past succeeded payments."""
    current = norm(current_iban)
    done = sorted(payments, key=lambda p: (p.created, p.id))
    total = sum((p.amount for p in done), Decimal("0.00"))
    recorded = [p for p in done if norm(p.iban)]
    ibans = tuple(dict.fromkeys(norm(p.iban) for p in recorded))
    last_iban = norm(recorded[-1].iban) if recorded else None
    name = merchant_name
    hold = None

    if error is not None:
        tier: Tier = "NEW"
        line = f"Leash could not read your payment history with {name} at Stripe."
    elif not done:
        tier = "NEW"
        line = f"First time paying {name}."
    elif last_iban is None:
        tier = "NEW"
        line = (f"You have paid {name} {_since(done)}, but Leash has no record of the IBAN those payments "
                "went to.")
    else:
        always = ibans == (last_iban,) and len(recorded) == len(done)
        where = ("to" if len(done) == 1 else "always to") if always else "last time to"
        line = f"You have paid {name} {_since(done)} ({_eur(total)}), {where} {dots(last_iban)}."
        if last_iban != current:
            tier = "CHANGED"
            hold = (f"{name}'s IBAN changed since your last payment ({dots(last_iban)} -> {dots(current)}). "
                    "This is how invoice fraud starts.")
        else:
            tier = "KNOWN"
    return History(merchant_name=name, current_iban=current, tier=tier, payments=len(done), total=total,
                   first=done[0].created if done else None, last=done[-1].created if done else None, ibans=ibans,
                   last_iban=last_iban, unrecorded=len(done) - len(recorded), line=line, hold_reason=hold,
                   error=error, payment_ids=tuple(p.id for p in done))


def list_payment_intents(client: StripeClient, customer: str, *, limit: int = PAGE,
                         starting_after: str | None = None) -> dict[str, Any]:
    """GET /v1/payment_intents?customer=..: one page, newest first."""
    params: dict[str, Any] = {"customer": customer, "limit": limit}
    if starting_after:
        params["starting_after"] = starting_after
    return client.request("GET", "/v1/payment_intents", params)


def read_intents(client: StripeClient, customer: str, *, merchant: str | None = None,
                 max_pages: int = MAX_PAGES) -> list[dict[str, Any]]:
    """The customer's EUR PaymentIntents, newest first, any status. With `merchant`, a PaymentIntent whose
    metadata names another merchant is left out (one customer is one (user, merchant) pair, so this is a
    safety net)."""
    out: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(max_pages):
        page = list_payment_intents(client, customer, starting_after=after)
        data = page.get("data") or []
        for pi in data:
            meta = pi.get("metadata") or {}
            if (pi.get("currency") or "eur").lower() != "eur":
                continue
            if merchant and meta.get("merchant") not in (None, "", merchant):
                continue
            out.append(pi)
        if not page.get("has_more") or not data:
            break
        after = data[-1]["id"]
    return out


def _cents(value: Any) -> Decimal:
    return (Decimal(value or 0) / 100).quantize(Decimal("0.01"))


def _created(pi: dict[str, Any]) -> datetime:
    return datetime.fromtimestamp(int(pi.get("created") or 0), UTC)


def succeeded(intents: Iterable[dict[str, Any]]) -> list[PastPayment]:
    """The succeeded ones, as the tiers read them."""
    return [PastPayment(id=pi["id"], amount=_cents(pi.get("amount_received") or pi.get("amount")),
                        created=_created(pi), iban=norm((pi.get("metadata") or {}).get(IBAN_KEY)) or None)
            for pi in intents if pi.get("status") == "succeeded"]


def read_payments(client: StripeClient, customer: str, *, merchant: str | None = None,
                  max_pages: int = MAX_PAGES) -> list[PastPayment]:
    """The customer's succeeded EUR PaymentIntents (see read_intents)."""
    return succeeded(read_intents(client, customer, merchant=merchant, max_pages=max_pages))


def check(client: StripeClient, customer: str, merchant_name: str, current_iban: str,
          merchant: str | None = None) -> History:
    """Read the history at Stripe and assess it. Stripe unreachable: NEW (more friction, never less)."""
    try:
        payments = read_payments(client, customer, merchant=merchant)
    except StripeError as e:
        return assess(merchant_name, current_iban, [], error=str(e))
    return assess(merchant_name, current_iban, payments)


# ---------- the merchant's record at Stripe (all payers) --------------------------------------------

RECORD_LABEL = "Merchant record at Stripe (demo account)"


def merchant_record(client: StripeClient, slug: str, name: str, *, max_pages: int = MAX_PAGES) -> dict[str, Any] | None:
    """Every succeeded payment to the merchant in this Stripe account, whoever paid: how long and how much
    the merchant has been paid through Stripe. `GET /v1/payment_intents/search?query=metadata['merchant']:
    '<slug>' AND status:'succeeded'` (search: a payment of the last minute may not show yet). In the demo
    all shops share one Stripe test account, so this is labelled "demo account"; in production it is the
    merchant's own Stripe account. None when Stripe cannot be searched."""
    query = f"metadata['merchant']:'{slug}' AND status:'succeeded'"
    rows: list[dict[str, Any]] = []
    page: str | None = None
    try:
        for _ in range(max_pages):
            params: dict[str, Any] = {"query": query, "limit": PAGE}
            if page:
                params["page"] = page
            res = client.request("GET", "/v1/payment_intents/search", params)
            rows += res.get("data") or []
            page = res.get("next_page")
            if not res.get("has_more") or not page:
                break
    except StripeError:
        return None
    rows = [r for r in rows if r.get("status") == "succeeded"]  # search filters on a cached status
    if not rows:
        return {"label": RECORD_LABEL, "since": None, "payments": 0, "payers": 0,
                "summary": f"Stripe has no succeeded payment to {name} in this account yet."}
    since = datetime.fromtimestamp(min(int(r.get("created") or 0) for r in rows), UTC)
    payers = len({r.get("customer") for r in rows})
    n = len(rows)
    return {"label": RECORD_LABEL, "since": since.isoformat(), "payments": n, "payers": payers,
            "summary": (f"Stripe has {n} succeeded payment{'s' if n != 1 else ''} to {name} in this account "
                        f"since {day(since)}, from {payers} payer{'s' if payers != 1 else ''}.")}


# ---------- the list behind "Your history with this shop" (GET /api/history/{slug}) ------------------

SOURCE = "Stripe test-mode PaymentIntents for this customer"
VIA = "Stripe bank transfer"
LIST_CAP = 50
OPEN_STATUSES = ("requires_action", "requires_payment_method", "requires_confirmation", "processing",
                 "partially_funded")
REFERENCE_KEY = "leash_reference"  # metadata stamped at settlement: the transfer reference of a paid order


def _status(pi: dict[str, Any]) -> str:
    st = pi.get("status")
    if st == "succeeded":
        return "succeeded"
    if st in OPEN_STATUSES and not pi.get("last_payment_error"):
        return "open"
    return "failed"  # canceled, or a payment error


def _instructions(pi: dict[str, Any]) -> dict[str, Any]:
    return ((pi.get("next_action") or {}).get("display_bank_transfer_instructions")) or {}


def _iban_of(pi: dict[str, Any]) -> str | None:
    """The IBAN Leash recorded for the order, else the one Stripe shows while it is open."""
    meta = norm((pi.get("metadata") or {}).get(IBAN_KEY))
    if meta:
        return meta
    for a in _instructions(pi).get("financial_addresses") or []:
        if a.get("type") == "iban" and (a.get("iban") or {}).get("iban"):
            return norm(a["iban"]["iban"])
    return None


def _product(pi: dict[str, Any]) -> str | None:
    """ "Lamy Safari fountain pen, charcoal × 1" from the description Leash writes ("<shop> · <product> × <qty>"),
    else the product slug in the metadata."""
    desc = str(pi.get("description") or "")
    if " · " in desc:
        return desc.split(" · ", 1)[1].strip() or None
    return (pi.get("metadata") or {}).get("product") or (desc or None)


def payment_row(pi: dict[str, Any], dashboard: Any = None) -> dict[str, Any]:
    """One row of the history list. `dashboard(pi_id)` gives the test-mode Dashboard link (None in sim)."""
    st = _status(pi)
    iban = _iban_of(pi)
    meta = pi.get("metadata") or {}
    amount = pi.get("amount_received") if st == "succeeded" else pi.get("amount")
    return {
        "date": _created(pi).isoformat(),
        "amount": f"{_cents(amount or pi.get('amount')):.2f}",
        "currency": (pi.get("currency") or "eur").upper(),
        "iban": dots(iban) if iban else None,
        "iban_full": iban,
        "status": st,
        "stripe_status": pi.get("status"),
        "product": _product(pi),
        "order_ref": _instructions(pi).get("reference") or meta.get(REFERENCE_KEY),
        "payment_intent": pi["id"],
        "mandate": meta.get("leash_mandate_id"),
        "dashboard_url": dashboard(pi["id"]) if dashboard else None,
        "via": VIA,
    }


def ibans_seen(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each IBAN the orders went to: first and last date, how many orders, how many paid. Oldest first."""
    seen: dict[str, dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: r["date"]):
        if not r["iban_full"]:
            continue
        e = seen.setdefault(r["iban_full"], {"iban": r["iban"], "iban_full": r["iban_full"], "first": r["date"],
                                             "last": r["date"], "count": 0, "paid": 0})
        e["last"] = r["date"]
        e["count"] += 1
        e["paid"] += r["status"] == "succeeded"
    return list(seen.values())


def detail(slug: str, name: str, intents: list[dict[str, Any]], current_iban: str | None, *,
           dashboard: Any = None, cap: int = LIST_CAP) -> dict[str, Any]:
    """GET /api/history/{slug}: the user's orders with the merchant, newest first (at most `cap`), and the
    tier they give for `current_iban` (None: no Stripe account for the merchant yet, so NEW)."""
    intents = sorted(intents, key=lambda pi: (int(pi.get("created") or 0), pi["id"]), reverse=True)
    rows = [payment_row(pi, dashboard) for pi in intents]
    h = assess(name, current_iban or "", succeeded(intents))
    return {
        "merchant": {"slug": slug, "name": name},
        "tier": h.tier,
        "summary": h.line,
        "hold_reason": h.hold_reason,
        "total": f"{h.total:.2f}",
        "currency": "EUR",
        "paid_count": h.payments,
        "current_iban": {"iban": dots(current_iban) if current_iban else None, "iban_full": norm(current_iban) or None},
        "payments": rows[:cap],
        "truncated": len(rows) > cap,
        "ibans_seen": ibans_seen(rows),
        "source": SOURCE,
    }
