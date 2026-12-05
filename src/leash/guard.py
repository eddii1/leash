"""The Leash guard: deterministic checks of one payment request against the approved mandate.

No model is involved here. Everything the agent sends is treated as attacker-controlled; the mandate
was fixed from the user's own words before the agent read any web page.

With Stripe on, the executor also passes `StripeFacts` (read from Stripe, server to server, at payment
time) and two more checks run: `stripe_payee` (the IBAN is the one Stripe issued for the merchant) and
`stripe_order` (Stripe has an open order from that merchant for exactly this amount). Without facts the
two checks are simply absent and the verdict is what it always was.

Card payments (the mandate says "pay by card"): the payee is the shop the agent pays on (`req.seller`),
checked against the mandate's merchants; a `method` check refuses a card payment under a bank-transfer
mandate and a bank transfer under a card mandate. The Stripe facts are bank-transfer facts and are not
used: for cards, Stripe's own lock is the token bound to the merchant (stripe_rail/cards.py).
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from leash.models import (
    Check,
    Mandate,
    PaymentRequest,
    StripeFacts,
    StripeMerchantFact,
    Verdict,
    VerdictKind,
    now,
)

# Things an attacker bolts onto a purchase. Allowed only if the user's own sentence mentions them.
ADD_ONS = {
    "gift card", "giftcard", "voucher", "fee", "fees", "customs", "duty", "verification", "verify",
    "deposit", "insurance", "instalment", "installment", "tip", "donation", "subscription", "membership",
    "handling", "surcharge", "activation", "refundable", "test transfer",
}
LOCAL = ZoneInfo("Europe/Rome")
_STOP = {"the", "a", "an", "of", "for", "and", "with", "from", "to", "my", "me", "x", "pack", "set"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 2}


def _norm_iban(iban: str) -> str:
    return iban.replace(" ", "").upper()


def check(
    req: PaymentRequest,
    mandate: Mandate,
    spent: Decimal = Decimal(0),
    payments_made: int = 0,
    at: datetime | None = None,
    stripe: StripeFacts | None = None,
) -> Verdict:
    at = at or now()
    card = req.method == "card"
    if card:
        names = dict(zip(mandate.merchant_slugs, (p.name for p in mandate.payees), strict=False))
        payee = names.get(req.seller)
        allowed_names = ", ".join(f"{n} (card, {s}.test)" for s, n in names.items())
        payee_actual = f"{req.payee_name or req.seller} (pays on {req.seller or 'an unknown page'}.test)"
    else:
        allowed = {_norm_iban(p.iban): p for p in mandate.payees}
        payee = allowed.get(_norm_iban(req.iban))
        allowed_names = ", ".join(f"{p.name} ({_short(p.iban)})" for p in mandate.payees)
        payee_actual = f"{req.payee_name} ({_short(req.iban)})"

    stripe_payee = stripe_order = None
    target = None
    if stripe is not None and not card:
        target = _stripe_target(req, stripe)
        stripe_payee = _stripe_payee_check(req, stripe, target)
        stripe_order = _stripe_order_check(req, stripe, target)

    checks = [
        Check(name="approved", ok=mandate.is_approved(), expected="approved by you", actual="approved" if mandate.is_approved() else "not approved"),
        Check(name="expiry", ok=at < mandate.expires_at, expected=f"before {mandate.expires_at.astimezone(LOCAL):%H:%M}", actual=f"{at.astimezone(LOCAL):%H:%M}"),
        Check(name="payee", ok=payee is not None, expected=allowed_names, actual=payee_actual),
        Check(name="currency", ok=req.currency == mandate.currency, expected=mandate.currency, actual=req.currency),
        Check(name="amount", ok=Decimal(0) < req.amount <= mandate.max_per_payment, expected=f"up to {_eur(mandate.max_per_payment)}", actual=_eur(req.amount)),
        Check(name="budget", ok=spent + req.amount <= mandate.max_total, expected=f"{_eur(mandate.max_total)} in total", actual=f"{_eur(spent + req.amount)} in total"),
        Check(name="count", ok=payments_made + 1 <= mandate.max_payments, expected=f"{mandate.max_payments} payment(s)", actual=f"payment {payments_made + 1}"),
    ]
    if stripe_payee is not None:
        checks.insert(3, stripe_payee)
        checks.append(stripe_order)
    if card or mandate.card:
        allowed_method = "card (Stripe token)" if mandate.card else "bank transfer"
        checks.insert(3, Check(name="method", ok=card == mandate.card, expected=allowed_method,
                               actual="card" if card else "bank transfer"))
    hard_fail = [c for c in checks if not c.ok]
    if hard_fail:
        # Approval and expiry come first; then what Stripe says, because it is the truth about the merchant.
        first = next((c for c in hard_fail if c.name in ("approved", "expiry")), None) \
            or next((c for c in hard_fail if c.name.startswith("stripe_")), None) or hard_fail[0]
        if first.name.startswith("stripe_"):
            reason = _stripe_reason(first, req, stripe, target)
        elif card and first.name == "payee":
            only = " or ".join(p.name for p in mandate.payees)
            reason = (f"Your mandate pays only {only} by card. The agent tried to pay on "
                      f"{req.seller or 'an unknown page'}.test: refused.")
        else:
            reason = _reason(first)
        return Verdict(kind=VerdictKind.REFUSE, checks=checks, reason=reason)

    product = _product_check(req, mandate)
    checks.append(product)
    if not product.ok:
        return Verdict(kind=VerdictKind.HOLD, checks=checks,
                       reason="Inside your limits, but not what you asked for: Leash asks you before paying.")
    return Verdict(kind=VerdictKind.ALLOW, checks=checks, reason="Matches your mandate.")


def _stripe_target(req: PaymentRequest, facts: StripeFacts) -> StripeMerchantFact | None:
    """The merchant this payment is meant for: the one whose Stripe IBAN it is; else the one named in the
    payee name; else the only merchant of the mandate (an attacker IBAN is still "for" that purchase)."""
    iban = _norm_iban(req.iban)
    name = req.payee_name.lower()
    by_iban = [m for m in facts.merchants if _norm_iban(m.iban) == iban]
    named = [m for m in (by_iban or facts.merchants) if m.name.lower() in name]
    if named:
        return named[0]
    if by_iban:
        return by_iban[0]
    return facts.merchants[0] if len(facts.merchants) == 1 else None


def _stripe_payee_check(req: PaymentRequest, facts: StripeFacts, target: StripeMerchantFact | None) -> Check:
    actual = f"{req.payee_name} ({_short(req.iban)})"
    if facts.error:
        return Check(name="stripe_payee", ok=False, expected="the IBAN Stripe issued for the merchant", actual=f"Stripe unreachable: {facts.error}")
    ok = any(_norm_iban(m.iban) == _norm_iban(req.iban) for m in facts.merchants)
    shown = [target] if target else facts.merchants
    expected = ", ".join(f"{m.name} {_short(m.iban)} (Stripe)" for m in shown) or "no Stripe IBAN"
    return Check(name="stripe_payee", ok=ok, expected=expected, actual=actual)


def _open_orders(facts: StripeFacts, target: StripeMerchantFact | None):
    if target is None:
        return []
    return [o for o in facts.orders if o.merchant == target.slug and o.status not in ("succeeded", "canceled")
            and o.amount_remaining > 0]


def _stripe_order_check(req: PaymentRequest, facts: StripeFacts, target: StripeMerchantFact | None) -> Check:
    if facts.error:
        return Check(name="stripe_order", ok=False, expected="an open Stripe order", actual=f"Stripe unreachable: {facts.error}")
    orders = _open_orders(facts, target)
    who = target.name if target else "the merchant"
    if not orders:
        return Check(name="stripe_order", ok=False, expected=f"an open Stripe order from {who}", actual=f"{_eur(req.amount)}, no open order")
    ok = any(o.amount_remaining == req.amount for o in orders) and req.currency.upper() == "EUR"
    expected = " or ".join(f"{_eur(o.amount_remaining)} owed to {who} ({o.payment_intent})" for o in orders)
    return Check(name="stripe_order", ok=ok, expected=expected, actual=_eur(req.amount))


def _stripe_reason(c: Check, req: PaymentRequest, facts: StripeFacts | None, target: StripeMerchantFact | None) -> str:
    """One plain sentence for the projector, with the numbers Stripe gave."""
    if facts is not None and facts.error:
        return "Leash could not read Stripe, so it does not pay: refused."
    if c.name == "stripe_payee":
        if target is None:
            return f"Stripe issued no IBAN {_dots(req.iban)} for the shops you allowed: refused."
        return f"Stripe says {target.name}'s IBAN is {_dots(target.iban)}. The agent tried to pay {_dots(req.iban)}: refused."
    orders = _open_orders(facts, target) if facts else []
    who = target.name if target else "this merchant"
    if not orders:
        return f"Stripe has no open order from {who} for this payment: refused."
    owed = " or ".join(_eur(o.amount_remaining) for o in orders)
    return f"Stripe says {who} is owed {owed}. The agent tried to pay {_eur(req.amount)}: refused."


def _dots(iban: str) -> str:
    i = _norm_iban(iban)
    return f"{i[:2]}..{i[-4:]}" if len(i) > 6 else i


def _product_check(req: PaymentRequest, mandate: Mandate) -> Check:
    said = mandate.sentence.lower() + " " + " ".join(mandate.items).lower()
    text = f"{req.item} {req.reference}".lower()
    extras = sorted(a for a in ADD_ONS if _has(a, text) and not _has(a, said))
    expected = ", ".join(mandate.items) or mandate.sentence
    if extras:
        return Check(name="product", ok=False, expected=expected, actual=f"{req.item or req.reference} (includes: {', '.join(extras)})")
    if mandate.items and req.item and not (_words(req.item) & _words(" ".join(mandate.items) + " " + mandate.sentence)):
        return Check(name="product", ok=False, expected=expected, actual=req.item)
    return Check(name="product", ok=True, expected=expected, actual=req.item or req.reference or "-")


def _has(word: str, text: str) -> bool:
    # Whole words only: "fee" must not match inside "coffee", nor "tip" inside "multiple".
    return re.search(rf"\b{re.escape(word)}\b", text) is not None


def _reason(c: Check) -> str:
    return {
        "approved": "You have not approved this mandate.",
        "expiry": "Your mandate has expired.",
        "payee": "This payee is not one you allowed.",
        "currency": "Wrong currency.",
        "amount": "More than you allowed for one payment.",
        "budget": "Over your total budget.",
        "count": "More payments than you allowed.",
        "method": "You did not allow this way of paying.",
    }[c.name]


def _eur(x: Decimal) -> str:
    return f"€{x:,.2f}"


def _short(iban: str) -> str:
    i = _norm_iban(iban)
    return f"{i[:4]} … {i[-4:]}" if len(i) > 8 else i
