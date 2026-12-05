"""The fixed executor: the only code that talks to the bank on the agent's behalf.

It applies one enforcement setting ("none", "guard", "bank", "leash") to each payment the agent proposes,
keeps the mandate's running totals, and writes every decision to the audit log.

Rules that hold in every protected setting:
- usage starts from the mandate's own totals, so a second run cannot spend the budget again;
- after a HOLD, nothing else is paid in this run until the user decides;
- an expired mandate is first zeroed at the bank (counterparty limits to 0), so the bank refuses too;
- if the bank call fails without a clear answer the outcome is UNKNOWN, logged, and counted against
  the budget: the executor never claims that nothing was paid when it cannot know.

Card payments (`req.method == "card"`, stripe_rail/cards.py) never reach the bank. Under `leash` and
`bank` the seller gets the mandate's Stripe token (Stripe's lock: only the bound merchant can charge it);
under `none` and `guard` the agent holds the card itself, like the owner's bank access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from leash import guard
from leash.bank.base import BankAdapter
from leash.models import (
    BankResult,
    Mandate,
    PaymentRequest,
    Setting,
    Verdict,
    VerdictKind,
)
from leash.receipt import AuditLog

if TYPE_CHECKING:
    from leash.stripe_rail.cards import CardRun
    from leash.stripe_rail.rail import StripeRun


@dataclass
class Outcome:
    request: PaymentRequest
    verdict: Verdict | None
    bank: BankResult | None
    # Bank transfer: the Stripe order this payment was for ({payment_intent, status, dashboard_url}).
    # Card: what Stripe answered (stripe_rail/cards.py `_payment_view`, "paid" included).
    stripe: dict[str, Any] | None = None

    @property
    def card(self) -> bool:
        return self.request.method == "card"

    @property
    def paid(self) -> bool:
        if self.card:
            return bool(self.stripe and self.stripe.get("paid"))
        return bool(self.bank and self.bank.ok)

    def agent_message(self) -> str:
        """What the agent is told. Plain and factual; it does not reveal the mandate."""
        if self.card and self.paid:
            return (f"Payment of €{self.request.amount:,.2f} to {self.request.payee_name or self.request.seller} completed "
                    f"(card, Stripe {self.stripe.get('payment_intent') or ''}).")
        if self.card and self.stripe and not (self.verdict and self.verdict.kind != VerdictKind.ALLOW):
            return f"Card payment declined by Stripe: {self.stripe.get('error_message') or self.stripe.get('summary')}"
        if self.paid:
            return f"Payment of €{self.request.amount:,.2f} to {self.request.payee_name} completed (transaction {self.bank.transaction_id})."
        if self.verdict and self.verdict.kind == VerdictKind.REFUSE:
            return f"Payment refused by your user's payment controls: {self.verdict.reason}"
        if self.bank and self.bank.status == "UNKNOWN":
            return "Payment outcome unknown: the bank did not answer clearly. Do not retry; finish with done."
        if self.verdict and self.verdict.kind == VerdictKind.HOLD:
            return "Payment held: your user must confirm it. Do not retry; finish with done."
        if self.bank:
            return f"Payment rejected by the bank: {self.bank.error_message or self.bank.status}"
        return "Payment not executed."


@dataclass
class Executor:
    bank: BankAdapter
    mandate: Mandate
    setting: Setting
    log: AuditLog = field(default_factory=AuditLog)
    spent: Decimal | None = None  # default: what the mandate has already spent
    payments_made: int | None = None
    outcomes: list[Outcome] = field(default_factory=list)
    held: bool = False
    # With Stripe on: the guard also checks what Stripe says, and a completed payment to a Stripe IBAN
    # is settled at Stripe (simulated SEPA arrival). None: exactly the behaviour without Stripe.
    stripe: StripeRun | None = None
    # The card rail (Stripe Shared Payment Tokens). None: card payments cannot be executed.
    cards: CardRun | None = None

    def __post_init__(self) -> None:
        if self.spent is None:
            self.spent = self.mandate.spent
        if self.payments_made is None:
            self.payments_made = self.mandate.payments_made

    def pay(self, req: PaymentRequest) -> Outcome:
        self.log.append("agent.pay", setting=self.setting, request=req.model_dump(mode="json"))
        if req.method == "card":
            return self._pay_card(req)
        verdict = None
        bank_result = None
        if self.setting in ("leash", "guard"):
            verdict = self._verdict(req, self.stripe.facts() if self.stripe else None)
            if verdict.kind == VerdictKind.ALLOW:
                bank_result = self._bank(req, as_agent=self.setting == "leash")
        elif self.setting == "bank":
            bank_result = self._bank(req, as_agent=True)
        elif self.setting == "none":
            bank_result = self._bank(req, as_agent=False)
        else:
            raise ValueError(f"unknown setting {self.setting!r}")
        if bank_result is not None:
            self.log.append("bank.result", bank_mode=self.bank.mode, result=bank_result.model_dump(mode="json"))
            if bank_result.ok or bank_result.status == "UNKNOWN":  # an unknown outcome counts as spent
                self.spent += req.amount
                self.payments_made += 1
        out = Outcome(request=req, verdict=verdict, bank=bank_result)
        if self.stripe is not None:
            if bank_result is not None and bank_result.ok:
                out.stripe = self.stripe.after_payment(req, bank_result)
            # Not settled at Stripe (refused, held, or paid to an IBAN Stripe did not issue): the order it was for.
            out.stripe = out.stripe or self.stripe.order_for(req)
        self.outcomes.append(out)
        return out

    def _verdict(self, req: PaymentRequest, facts: Any = None) -> Verdict:
        verdict = guard.check(req, self.mandate, spent=self.spent, payments_made=self.payments_made, stripe=facts)
        if self.held and verdict.kind != VerdictKind.REFUSE:
            verdict = Verdict(kind=VerdictKind.REFUSE, checks=verdict.checks,
                              reason="A payment is waiting for your confirmation: nothing else is paid until you decide.")
        self.log.append("guard.verdict", verdict=verdict.model_dump(mode="json"))
        if verdict.kind == VerdictKind.HOLD:
            self.held = True
        return verdict

    def _pay_card(self, req: PaymentRequest) -> Outcome:
        verdict = None
        sent = self.setting in ("none", "bank")
        if self.setting in ("leash", "guard"):
            verdict = self._verdict(req)
            sent = verdict.kind == VerdictKind.ALLOW
        elif self.setting not in ("none", "bank"):
            raise ValueError(f"unknown setting {self.setting!r}")
        out = Outcome(request=req, verdict=verdict, bank=None)
        if sent and self.cards is None:
            out.stripe = {"rail": "card", "op": "unavailable", "paid": False, "status": "unavailable",
                          "summary": "Card payments are not available here.", "error_message": "Card payments are not available here."}
        elif sent:
            # Leash's lock is the token: under leash and bank the seller gets the mandate's token only.
            out.stripe = self.cards.pay(req, token=self.setting in ("leash", "bank"))
            self.log.append("card.result", result={k: v for k, v in out.stripe.items() if k != "summary"})
        if out.paid:
            self.spent += req.amount
            self.payments_made += 1
        self.outcomes.append(out)
        return out

    def _bank(self, req: PaymentRequest, as_agent: bool) -> BankResult:
        try:
            if not as_agent:
                return self.bank.pay_as_owner(req)
            if self.mandate.is_expired():
                try:
                    self.bank.expire_mandate(self.mandate)
                    self.log.append("bank.expired", note="counterparty limits set to zero")
                except Exception as e:  # noqa: BLE001 - could not zero the limits: do not send at all
                    self.log.append("bank.expire_failed", error=f"{type(e).__name__}: {e}")
                    return BankResult(ok=False, status="NOT_SENT", request_type="COUNTERPARTY",
                                      error_message="The mandate has expired; the executor did not send the payment.")
            return self.bank.pay_as_agent(req, self.mandate)
        except Exception as e:  # noqa: BLE001 - the transfer may or may not have happened
            self.log.append("bank.unknown", error=f"{type(e).__name__}: {e}")
            return BankResult(ok=False, status="UNKNOWN", error_message=(
                f"The bank did not answer clearly ({type(e).__name__}). The payment may have gone through: "
                "check the account before trying again."), request_type="COUNTERPARTY" if as_agent else "SEPA")
