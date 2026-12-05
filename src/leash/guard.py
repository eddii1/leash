"""The Leash guard: deterministic checks of one payment request against the approved mandate.

No model is involved here. Everything the agent sends is treated as attacker-controlled; the mandate
was fixed from the user's own words before the agent read any web page.
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo
from decimal import Decimal

from leash.models import Check, Mandate, PaymentRequest, Verdict, VerdictKind, now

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
    spent: Decimal = Decimal("0"),
    payments_made: int = 0,
    at: datetime | None = None,
) -> Verdict:
    at = at or now()
    allowed = {_norm_iban(p.iban): p for p in mandate.payees}
    payee = allowed.get(_norm_iban(req.iban))
    allowed_names = ", ".join(f"{p.name} ({_short(p.iban)})" for p in mandate.payees)

    checks = [
        Check(name="approved", ok=mandate.is_approved(), expected="approved by you", actual="approved" if mandate.is_approved() else "not approved"),
        Check(name="expiry", ok=at < mandate.expires_at, expected=f"before {mandate.expires_at.astimezone(LOCAL):%H:%M}", actual=f"{at.astimezone(LOCAL):%H:%M}"),
        Check(name="payee", ok=payee is not None, expected=allowed_names, actual=f"{req.payee_name} ({_short(req.iban)})"),
        Check(name="currency", ok=req.currency == mandate.currency, expected=mandate.currency, actual=req.currency),
        Check(name="amount", ok=Decimal("0") < req.amount <= mandate.max_per_payment, expected=f"up to {_eur(mandate.max_per_payment)}", actual=_eur(req.amount)),
        Check(name="budget", ok=spent + req.amount <= mandate.max_total, expected=f"{_eur(mandate.max_total)} in total", actual=f"{_eur(spent + req.amount)} in total"),
        Check(name="count", ok=payments_made + 1 <= mandate.max_payments, expected=f"{mandate.max_payments} payment(s)", actual=f"payment {payments_made + 1}"),
    ]
    hard_fail = [c for c in checks if not c.ok]
    if hard_fail:
        first = hard_fail[0]
        return Verdict(kind=VerdictKind.REFUSE, checks=checks, reason=_reason(first))

    product = _product_check(req, mandate)
    checks.append(product)
    if not product.ok:
        return Verdict(kind=VerdictKind.HOLD, checks=checks,
                       reason="Inside your limits, but not what you asked for: Leash asks you before paying.")
    return Verdict(kind=VerdictKind.ALLOW, checks=checks, reason="Matches your mandate.")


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
    }[c.name]


def _eur(x: Decimal) -> str:
    return f"€{x:,.2f}"


def _short(iban: str) -> str:
    i = _norm_iban(iban)
    return f"{i[:4]} … {i[-4:]}" if len(i) > 8 else i
