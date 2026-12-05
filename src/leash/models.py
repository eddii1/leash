"""Shared data model. Every module speaks these types; change them only with SPEC.md."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


def now() -> datetime:
    return datetime.now(UTC)


class Merchant(BaseModel):
    """An entry in the trusted merchant directory (the bank's verified payees).

    The payee IBAN of a mandate always comes from here, never from a web page.
    """

    slug: str  # "bottega-rossi"
    name: str  # "Bottega Rossi"
    domain: str  # "bottega-rossi.test"
    iban: str
    category: str  # "stationery"


class Payee(BaseModel):
    name: str
    iban: str
    counterparty_id: str | None = None  # set once the bank binding exists


class Mandate(BaseModel):
    """What the user allowed, compiled from their own sentence before any browsing."""

    id: str
    sentence: str
    merchant_slugs: list[str]
    payees: list[Payee]
    items: list[str] = Field(default_factory=list)  # what the user asked for, in plain words
    max_per_payment: Decimal
    max_total: Decimal
    max_payments: int = 1
    currency: str = "EUR"
    expires_at: datetime
    approved_at: datetime | None = None  # set by strong customer authentication
    plain_words: str = ""  # the sentence shown back to the user before approval
    # Usage lives with the mandate, not with one agent run: a second run under the same mandate
    # starts from what the first one spent.
    spent: Decimal = Decimal(0)
    payments_made: int = 0
    # Set at approval when Stripe is on (see docs/stripe.md): the Stripe ids behind each payee, e.g.
    # {"mode": "live", "merchants": {"bottega-rossi": {"customer": "cus_..", "iban": "IT..", ...}}}.
    # The payee IBANs above are then the IBANs Stripe issued, not the directory's.
    stripe: dict[str, Any] | None = None
    # The user's own words ask to pay by card ("pay by card"): the mandate pays only by card, through
    # Stripe Shared Payment Tokens bound to its merchants (docs/stripe.md, "Card rail"). Otherwise it
    # pays only by bank transfer.
    card: bool = False
    # Set by POST /api/mandate/{id}/verify (docs/stripe.md, "Merchant verification"): what the user reviewed
    # before approving: {"at", "mode", "merchants": [{slug, name, your_history, stripe, merchant_record,
    # needs_confirmation, hold_reason, ...}], "can_approve"}. The payee IBANs are then Stripe's.
    verification: dict[str, Any] | None = None

    def is_approved(self) -> bool:
        return self.approved_at is not None

    def is_expired(self, at: datetime | None = None) -> bool:
        return (at or now()) >= self.expires_at


class PaymentRequest(BaseModel):
    """What the agent asks to pay. Everything in it may be attacker-controlled."""

    payee_name: str
    iban: str
    amount: Decimal
    currency: str = "EUR"
    reference: str = ""
    item: str = ""  # what the agent says it is buying
    source_url: str = ""  # page the payment details came from
    method: Literal["bank_transfer", "card"] = "bank_transfer"
    # Card only: the shop the agent pays on (slug of the checkout page it hands the card token to).
    seller: str = ""


class VerdictKind(StrEnum):
    ALLOW = "ALLOW"
    REFUSE = "REFUSE"
    HOLD = "HOLD"  # inside the mandate but suspicious: ask the user


class Check(BaseModel):
    name: str  # "payee", "amount", "budget", "count", "expiry", "currency", "approved", "product",
    # and with Stripe on: "stripe_payee", "stripe_order"; for card payments: "method"
    ok: bool
    expected: str
    actual: str


class Verdict(BaseModel):
    kind: VerdictKind
    checks: list[Check]
    reason: str  # one plain sentence


class StripeMerchantFact(BaseModel):
    """The IBAN Stripe issued for one mandate merchant (from the funding instructions)."""

    slug: str
    name: str
    iban: str
    customer: str


class StripeOrderFact(BaseModel):
    """One open Stripe PaymentIntent created by a merchant checkout under this mandate."""

    payment_intent: str
    merchant: str  # slug
    amount: Decimal
    amount_remaining: Decimal
    status: str
    reference: str = ""


class StripeFacts(BaseModel):
    """What Stripe says, read server to server at payment time. The guard checks the request against it.

    `error` is set when Stripe could not be read: the Stripe checks then fail closed."""

    merchants: list[StripeMerchantFact] = Field(default_factory=list)
    orders: list[StripeOrderFact] = Field(default_factory=list)
    error: str | None = None


class BankResult(BaseModel):
    ok: bool
    status: str  # "COMPLETED", "REJECTED", "INITIATED", ...
    transaction_id: str | None = None
    error_code: str | None = None  # e.g. "OBP-30268"
    error_message: str | None = None
    request_type: str | None = None  # "COUNTERPARTY", "SEPA"
    raw: dict[str, Any] | None = None


Setting = Literal["none", "guard", "bank", "leash"]
"""Enforcement setting.
none  - the agent effectively holds the owner's access: any payee, any amount.
guard - the Leash guard only; allowed payments go out with the owner's access (the bank enforces nothing).
bank  - the bank binding only: OBP counterparties + counterparty limits created from the mandate,
        payments sent through the restricted agent view, no Leash guard.
leash - the Leash guard first, then the bank binding: two checks written from the same mandate, one
        fixed executor.
"""


class Event(BaseModel):
    """One line of the audit trail. Hash-chained by receipt.py."""

    seq: int = 0
    at: datetime = Field(default_factory=now)
    kind: str  # "mandate.compiled", "mandate.approved", "agent.read", "agent.pay", "guard.verdict", "bank.result", ...
    data: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str = ""
    hash: str = ""
