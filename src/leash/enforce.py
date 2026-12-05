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

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from leash import guard, paytrace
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
    # What happened behind the payment, secrets stripped (paytrace.py): the payment event's `trace`.
    trace: dict[str, Any] | None = None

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
    started: float = field(default_factory=time.monotonic)  # run start: the payment trace's t = 0

    def __post_init__(self) -> None:
        if self.spent is None:
            self.spent = self.mandate.spent
        if self.payments_made is None:
            self.payments_made = self.mandate.payments_made

    def pay(self, req: PaymentRequest) -> Outcome:
        self.log.append("agent.pay", setting=self.setting, request=req.model_dump(mode="json"))
        trace = paytrace.PaymentTrace(started=self.started, secrets=self.bank.secrets())
        with paytrace.tracing(trace):
            trace.add("agent", "info", _asks(req), data=req.model_dump(mode="json"))
            out = self._pay_card(req, trace) if req.method == "card" else self._pay_transfer(req, trace)
            self._close(out, trace)
        out.trace = trace.to_json()
        return out

    def _pay_transfer(self, req: PaymentRequest, trace: paytrace.PaymentTrace) -> Outcome:
        verdict = None
        bank_result = None
        if self.setting in ("leash", "guard"):
            verdict = self._verdict(req, self.stripe.facts() if self.stripe else None)
            _trace_verdict(trace, verdict)
            as_agent = self.setting == "leash"
            if verdict.kind == VerdictKind.ALLOW:
                bank_result = self._bank(req, as_agent=as_agent, trace=trace)
            else:
                trace.not_sent(_NOT_SENT[verdict.kind], self.bank.payment_call(req, self.mandate, as_agent))
                trace.add("leash", "warn" if verdict.kind == VerdictKind.HOLD else "block",
                          "Nothing was sent to the bank.")
        elif self.setting == "bank":
            trace.add("leash", "info", "Leash guard off (setting bank): the bank's own limits decide.")
            bank_result = self._bank(req, as_agent=True, trace=trace)
        elif self.setting == "none":
            trace.add("leash", "info", "No protection (setting none): the agent pays with the owner's access.")
            bank_result = self._bank(req, as_agent=False, trace=trace)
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

    def _pay_card(self, req: PaymentRequest, trace: paytrace.PaymentTrace) -> Outcome:
        verdict = None
        sent = self.setting in ("none", "bank")
        if self.setting in ("leash", "guard"):
            verdict = self._verdict(req)
            _trace_verdict(trace, verdict)
            sent = verdict.kind == VerdictKind.ALLOW
        elif self.setting not in ("none", "bank"):
            raise ValueError(f"unknown setting {self.setting!r}")
        trace.bank = {"sent": False, "call": None, "note": "Card payment: no bank call. Stripe charges the card."}
        out = Outcome(request=req, verdict=verdict, bank=None)
        if sent and self.cards is None:
            out.stripe = {"rail": "card", "op": "unavailable", "paid": False, "status": "unavailable",
                          "summary": "Card payments are not available here.", "error_message": "Card payments are not available here."}
        elif sent:
            # Leash's lock is the token: under leash and bank the seller gets the mandate's token only.
            out.stripe = self.cards.pay(req, token=self.setting in ("leash", "bank"))
            self.log.append("card.result", result={k: v for k, v in out.stripe.items() if k != "summary"})
            _trace_card(trace, req, out.stripe, token=self.setting in ("leash", "bank"))
        else:
            trace.add("leash", "warn" if verdict and verdict.kind == VerdictKind.HOLD else "block",
                      "Nothing was sent to Stripe.")
        if out.paid:
            self.spent += req.amount
            self.payments_made += 1
        self.outcomes.append(out)
        return out

    def _close(self, out: Outcome, trace: paytrace.PaymentTrace) -> None:
        """The payment's last log line: what the agent is told, and the mandate's usage after it."""
        level = "info" if out.paid else ("warn" if out.verdict and out.verdict.kind == VerdictKind.HOLD
                                         or (out.bank and out.bank.status == "UNKNOWN") else "block")
        trace.add("leash", level, f"Leash tells the agent: {out.agent_message()}", data={
            "paid": out.paid, "mandate_spent": f"{self.spent:.2f}", "mandate_max_total": f"{self.mandate.max_total:.2f}",
            "mandate_payments": self.payments_made, "mandate_max_payments": self.mandate.max_payments})

    def _bank(self, req: PaymentRequest, as_agent: bool, trace: paytrace.PaymentTrace) -> BankResult:
        result = self._send(req, as_agent, trace)
        if trace.bank["sent"]:
            return result
        planned = self.bank.payment_call(req, self.mandate, as_agent)
        if result.status == "UNKNOWN":
            # The request may have reached the bank: show it, with no answer.
            call = {k: planned[k] for k in ("method", "path", "request")} if planned else None
            trace.bank = {"sent": True, "call": call and {**call, "response": None, "status": None},
                          "note": result.error_message or "", "mode": self.bank.mode}
            trace.add("bank", "warn", result.error_message or "The bank did not answer clearly.")
        else:
            trace.not_sent(result.error_message or "Not sent to the bank.", planned)
            trace.add("leash", "block", result.error_message or "Nothing was sent to the bank.")
        return result

    def _send(self, req: PaymentRequest, as_agent: bool, trace: paytrace.PaymentTrace) -> BankResult:
        try:
            if not as_agent:
                return self.bank.pay_as_owner(req)
            if self.mandate.is_expired():
                try:
                    self.bank.expire_mandate(self.mandate)
                    self.log.append("bank.expired", note="counterparty limits set to zero")
                    trace.add("leash", "warn", "The mandate has expired: Leash set its limits at the bank to zero first.")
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


_NOT_SENT = {
    VerdictKind.REFUSE: "Leash refused before the bank: nothing was sent.",
    VerdictKind.HOLD: "Leash held the payment for your confirmation: nothing was sent.",
}

_CHECK_LABELS = {
    "approved": "Approved", "expiry": "Valid until", "payee": "Payee", "method": "Payment method",
    "currency": "Currency", "amount": "Amount", "budget": "Total", "count": "Number of payments",
    "product": "Product", "stripe_payee": "Stripe IBAN", "stripe_order": "Stripe order",
}


def _dots(iban: str) -> str:
    iban = iban.replace(" ", "").upper()
    return f"{iban[:2]}..{iban[-4:]}" if len(iban) > 6 else iban


def _asks(req: PaymentRequest) -> str:
    amount = f"€{req.amount:,.2f}" if req.currency == "EUR" else f"{req.amount:,.2f} {req.currency}"
    if req.method == "card":
        return f"The agent asks to pay {amount} by card at {req.payee_name or req.seller}."
    return f"The agent asks to pay {amount} to {req.payee_name} ({_dots(req.iban)})."


def _trace_verdict(trace: paytrace.PaymentTrace, verdict: Verdict) -> None:
    """Each guard check in the order the guard ran it, then the verdict."""
    fail = "warn" if verdict.kind == VerdictKind.HOLD else "block"
    for c in verdict.checks:
        label = _CHECK_LABELS.get(c.name, c.name)
        trace.add("leash", "info" if c.ok else fail,
                  f"{'Passed' if c.ok else 'Failed'}: {label}, {c.actual} (expected {c.expected})",
                  data={"check": c.name, "ok": c.ok, "expected": c.expected, "actual": c.actual})
    if verdict.kind == VerdictKind.ALLOW:
        trace.add("leash", "info", "Leash allows the payment: every check passed.")
    elif verdict.kind == VerdictKind.HOLD:
        trace.add("leash", "warn", f"Leash holds the payment for you: {verdict.reason}")
    else:
        trace.add("leash", "block", f"Leash refuses: {verdict.reason}")


def _trace_card(trace: paytrace.PaymentTrace, req: PaymentRequest, answer: dict[str, Any], token: bool) -> None:
    """The card charge Stripe answered (stripe_rail/cards.py). One PaymentIntent create, confirmed, with the
    mandate's token (Leash) or the card itself; not sent when Leash holds no token for it."""
    sent = answer.get("op") not in ("unavailable",) and answer.get("reason") != "not_issued"
    pay_with = (f"payment_method_data[shared_payment_granted_token]={answer.get('token') or '-'}" if token
                else "payment_method=pm_card_visa")
    entry = {
        "op": answer.get("op"), "method": "POST" if sent else None, "path": "/v1/payment_intents" if sent else None,
        "request_summary": (f"amount={int(req.amount * 100)}, currency={req.currency.lower()}, {pay_with}, confirm=true"
                            if sent else "not sent"),
        "response_summary": answer.get("summary") or answer.get("error_message") or "",
        "status": answer.get("status"),
        "dashboard_url": answer.get("dashboard_url"),
    }
    trace.stripe.append(entry)
    trace.add("stripe", "info" if answer.get("paid") else "block", f"Stripe {entry['op']}: {entry['response_summary']}")
