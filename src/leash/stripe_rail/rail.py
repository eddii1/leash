"""The Stripe bank-transfer rail: who to pay and what is owed come from Stripe, server to server.

"The page can lie about who to pay. Stripe can't."

- Merchant identity: one Stripe Customer per (Leash user, merchant), found by email and created once
  (metadata leash_merchant=<slug>), with manual cash reconciliation. Its EU bank-transfer funding
  instructions give the IBAN Stripe issued for paying that merchant. At approval, that IBAN becomes the
  mandate payee, so the OBP counterparty and its limits point at it (`StripeRail.bind`).
- Checkout: opening a merchant checkout under a mandate creates (or reuses) a confirmed customer_balance
  PaymentIntent for the checkout total; the page shows Stripe's IBAN, reference and amount.
- Guard: `StripeRun.facts()` reads the mandate's merchants and open PaymentIntents from Stripe at payment
  time; guard.py checks `stripe_payee` and `stripe_order` against them.
- Settlement: after the bank completes a payment to a Stripe IBAN, Leash simulates the SEPA transfer
  arriving at Stripe (test helper fund_cash_balance, with the PaymentIntent's reference), applies it to
  that PaymentIntent and waits for `succeeded`. OBP sandbox money cannot reach Stripe, so the arrival is
  simulated and labelled so. A merchant order still open at the end of a run is reported as unpaid.

In production every shop would be a Stripe Connect account; the demo shops share one test account.
Modes: "live" (Stripe test mode, STRIPE_SECRET_KEY), "sim" (fake.py, LEASH_STRIPE=sim), "off".
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from leash import registry
from leash.models import (
    BankResult,
    Mandate,
    PaymentRequest,
    StripeFacts,
    StripeMerchantFact,
    StripeOrderFact,
)
from leash.stripe_rail.api import StripeClient, StripeError, dashboard_url

log = logging.getLogger("leash.stripe")

Mode = Literal["live", "sim", "off"]
# Stripe issues EU bank-transfer IBANs for DE, FR, IE or NL only; it refuses IT
# ("The country provided (IT) is not supported for `eu_bank_transfer` details", 2026-12-05).
DEFAULT_COUNTRY = "IE"
OPEN = ("requires_action", "requires_payment_method", "requires_confirmation", "partially_funded")
POLL_S, POLL_TIMEOUT_S = 0.5, 10.0


def stripe_mode(env: Mapping[str, str] | None = None) -> Mode:
    env = os.environ if env is None else env
    flag = (env.get("LEASH_STRIPE") or "").strip().lower()
    if flag in ("off", "0", "false", "no"):
        return "off"
    if flag == "sim":
        return "sim"
    if env.get("STRIPE_SECRET_KEY"):
        return "live"
    if flag == "live":
        raise StripeError("LEASH_STRIPE=live needs STRIPE_SECRET_KEY=sk_test_... in .env")
    return "off"


def make_rail(env: Mapping[str, str] | None = None) -> StripeRail | None:
    env = os.environ if env is None else env
    mode = stripe_mode(env)
    country = (env.get("LEASH_STRIPE_IBAN_COUNTRY") or DEFAULT_COUNTRY).upper()
    user = env.get("LEASH_USER") or "demo"
    if mode == "off":
        return None
    if mode == "sim":
        from leash.stripe_rail.fake import FakeStripe

        fake = FakeStripe()
        return StripeRail(StripeClient("sk_test_sim", transport=fake.transport(), live=False), "sim",
                          user=user, country=country, fake=fake)
    return StripeRail(StripeClient(env["STRIPE_SECRET_KEY"]), "live", user=user, country=country)


def cents(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal(1)))


def euros(value: int | None) -> Decimal:
    return (Decimal(value or 0) / 100).quantize(Decimal("0.01"))


def dots(iban: str) -> str:
    i = iban.replace(" ", "").upper()
    return f"{i[:2]}..{i[-4:]}" if len(i) > 6 else i


def _norm(iban: str) -> str:
    return iban.replace(" ", "").upper()


@dataclass
class MerchantAccount:
    slug: str
    name: str
    customer: str
    iban: str
    account_holder_name: str
    bic: str
    country: str


@dataclass
class CheckoutIntent:
    id: str
    mandate_id: str
    merchant: str
    merchant_name: str
    customer: str
    product: str
    qty: int
    amount: Decimal
    amount_remaining: Decimal
    status: str
    reference: str
    iban: str
    account_holder_name: str
    bic: str
    created_at: float = field(default_factory=time.time)

    def is_open(self) -> bool:
        return self.status in OPEN and self.amount_remaining > 0

    def page(self, live: bool) -> dict[str, Any]:
        """What the checkout page shows (render.py `stripe=`)."""
        return {"payment_intent": self.id, "iban": self.iban, "account_holder_name": self.account_holder_name,
                "bic": self.bic, "reference": self.reference, "amount": self.amount_remaining or self.amount,
                "status": self.status, "live": live}


class StripeRail:
    def __init__(self, client: StripeClient, mode: Mode, *, user: str = "demo", country: str = DEFAULT_COUNTRY,
                 fake: Any = None) -> None:
        self.client = client
        self.mode = mode
        self.user = user
        self.country = country
        self.fake = fake  # the in-memory Stripe in sim mode (tests read it)
        self._accounts: dict[str, MerchantAccount] = {}
        self._intents: dict[tuple[str, str, str, int], CheckoutIntent] = {}
        self._by_id: dict[str, CheckoutIntent] = {}
        self._lock = threading.RLock()

    @property
    def live(self) -> bool:
        return self.mode == "live"

    def url(self, obj_id: str) -> str | None:
        return dashboard_url(obj_id) if self.live else None

    # merchant identity -----------------------------------------------------------------------------

    def customer_email(self, slug: str) -> str:
        return f"leash-{self.user}+{slug}@example.com"

    def existing_customer(self, slug: str, refresh: bool = False) -> str | None:
        """The (user, merchant) Customer id if it already exists at Stripe; never creates one. `refresh`
        asks Stripe even when the customer is cached (verify and history show that request)."""
        cached = self._accounts.get(slug)
        if cached and not refresh:
            return cached.customer
        cus = self.client.find_customer(self.customer_email(slug))
        return cus["id"] if cus else None

    def merchant_account(self, slug: str, refresh: bool = False) -> MerchantAccount:
        """The merchant's Stripe Customer and the IBAN Stripe issued for it. Cached; `refresh` asks Stripe
        for the funding instructions again (the merchant review before approval does, so a changed IBAN
        shows there and approval binds exactly what the user reviewed)."""
        with self._lock:
            cached = self._accounts.get(slug)
            if cached and not refresh:
                return cached
            m = registry.by_slug(slug)
            if m is None:
                raise StripeError(f"{slug} is not in the trusted merchant directory")
            email = self.customer_email(slug)
            if cached:
                cus = {"id": cached.customer}  # known customer: only the funding instructions are read again
            else:
                cus = self.client.find_customer(email)
                if cus is None:
                    cus = self.client.create_customer(
                        name=f"{m.name} · Leash {self.user}", email=email,
                        metadata={"leash_merchant": slug, "leash_user": self.user},
                        idempotency_key=f"leash-cus-{self.user}-{slug}-{uuid.uuid4().hex[:8]}")
                else:
                    # Manual reconciliation: a leftover in the cash balance must never silently pay the next order.
                    self.client.update_customer(cus["id"], {"cash_balance": {"settings": {"reconciliation_mode": "manual"}}})
            fi = self.client.funding_instructions(cus["id"], self.country)
            addr = _iban_address((fi.get("bank_transfer") or {}).get("financial_addresses"))
            if not addr.get("iban"):
                raise StripeError(f"Stripe returned no IBAN for {m.name}")
            acct = MerchantAccount(slug=slug, name=m.name, customer=cus["id"], iban=_norm(addr["iban"]),
                                   account_holder_name=addr.get("account_holder_name") or "",
                                   bic=addr.get("bic") or "", country=addr.get("country") or self.country)
            same = [a.name for a in self._accounts.values() if a.iban == acct.iban and a.slug != slug]
            if same:
                # Sandboxes may hand out the same (invalid) IBAN to several customers. Payee checks still hold:
                # an attacker IBAN never equals a Stripe-issued one.
                log.warning("Stripe issued the same IBAN %s to %s and %s", dots(acct.iban), m.name, ", ".join(same))
            self._accounts[slug] = acct
            return acct

    def bind(self, mandate: Mandate) -> tuple[Mandate, list[dict[str, Any]]]:
        """At approval: the mandate's payee IBANs become the IBANs Stripe issued for its merchants."""
        accounts = [self.merchant_account(s) for s in mandate.merchant_slugs]
        by_name = {a.name: a for a in accounts}
        payees = []
        for i, p in enumerate(mandate.payees):
            acct = by_name.get(p.name) or (accounts[i] if i < len(accounts) else None)
            payees.append(p.model_copy(update={"iban": acct.iban}) if acct else p)
        info = {a.slug: {"merchant_name": a.name, "customer": a.customer, "iban": a.iban,
                         "account_holder_name": a.account_holder_name, "bic": a.bic,
                         "directory_iban": registry.by_slug(a.slug).iban, "dashboard_url": self.url(a.customer)}
                for a in accounts}
        bound = mandate.model_copy(update={"payees": payees, "stripe": {"mode": self.mode, "merchants": info}})
        public = [{"merchant": a.slug, "merchant_name": a.name, "customer": a.customer, "iban": a.iban,
                   "account_holder_name": a.account_holder_name, "dashboard_url": self.url(a.customer),
                   "live": self.live} for a in accounts]
        return bound, public

    # checkout --------------------------------------------------------------------------------------

    def checkout_intent(self, mandate_id: str, slug: str, product: str, qty: int, amount: Decimal,
                        product_name: str = "", any_status: bool = False) -> tuple[CheckoutIntent, bool]:
        """The PaymentIntent for this checkout, created on first sight. Returns (intent, created).
        The agent's read reuses an open one (a paid order means a new order); the human view
        (`any_status`) shows the latest one whatever its status, so it never opens orders of its own."""
        key = (mandate_id, slug, product, qty)
        with self._lock:
            cached = self._intents.get(key)
            if cached and cached.amount == amount and (any_status or cached.is_open()):
                return cached, False
            acct = self.merchant_account(slug)
            pi = self.client.create_bank_transfer_intent(
                amount_cents=cents(amount), customer=acct.customer, country=self.country,
                description=f"{acct.name} · {product_name or product} × {qty}",
                # leash_payee_iban: where this order is paid. A succeeded PaymentIntent does not show it any
                # more, and the history check (history.py) compares it with the IBAN Stripe gives next time.
                metadata={"leash_mandate_id": mandate_id, "merchant": slug, "product": product, "qty": str(qty),
                          "leash_payee_iban": acct.iban},
                idempotency_key=f"leash-pi-{uuid.uuid4().hex}")
            intent = self._from_stripe(pi, mandate_id=mandate_id, acct=acct, product=product, qty=qty)
            if intent.iban and intent.iban != acct.iban:
                log.warning("PaymentIntent %s shows IBAN %s, funding instructions gave %s", intent.id,
                            dots(intent.iban), dots(acct.iban))
            self._intents[key] = intent
            self._by_id[intent.id] = intent
            return intent, True

    def refresh(self, intent: CheckoutIntent) -> CheckoutIntent:
        pi = self.client.retrieve_payment_intent(intent.id)
        with self._lock:
            _update(intent, pi)
        return intent

    def intents_for(self, mandate_id: str) -> list[CheckoutIntent]:
        with self._lock:
            return sorted((i for i in self._by_id.values() if i.mandate_id == mandate_id), key=lambda i: i.created_at)

    def _from_stripe(self, pi: dict, *, mandate_id: str, acct: MerchantAccount, product: str, qty: int) -> CheckoutIntent:
        intent = CheckoutIntent(id=pi["id"], mandate_id=mandate_id, merchant=acct.slug, merchant_name=acct.name,
                                customer=acct.customer, product=product, qty=qty, amount=euros(pi["amount"]),
                                amount_remaining=euros(pi["amount"]), status=pi["status"], reference="",
                                iban=acct.iban, account_holder_name=acct.account_holder_name, bic=acct.bic)
        _update(intent, pi)
        return intent

    # events ----------------------------------------------------------------------------------------

    def event(self, op: str, *, obj_id: str, merchant: str, summary: str, status: str = "", amount: Decimal | None = None,
              iban: str = "", reference: str = "", **extra: Any) -> dict[str, Any]:
        m = registry.by_slug(merchant)
        ev = {"type": "stripe", "op": op, "id": obj_id, "status": status,
              "amount": f"{amount:.2f}" if amount is not None else None, "currency": "EUR",
              "merchant": merchant, "merchant_name": m.name if m else merchant, "iban": iban,
              "reference": reference, "summary": summary, "dashboard_url": self.url(obj_id), "live": self.live}
        ev.update(extra)
        return ev


def _iban_address(addresses: list[dict] | None) -> dict:
    return next((a.get("iban") or {} for a in addresses or [] if a.get("type") == "iban"), {})


def _update(intent: CheckoutIntent, pi: dict) -> None:
    intent.status = pi["status"]
    intent.amount = euros(pi["amount"])
    ins = (pi.get("next_action") or {}).get("display_bank_transfer_instructions") or {}
    if ins:
        intent.amount_remaining = euros(ins.get("amount_remaining"))
        intent.reference = ins.get("reference") or intent.reference
        addr = _iban_address(ins.get("financial_addresses"))
        if addr.get("iban"):
            intent.iban = _norm(addr["iban"])
            intent.account_holder_name = addr.get("account_holder_name") or intent.account_holder_name
            intent.bic = addr.get("bic") or intent.bic
    elif pi["status"] == "succeeded":
        intent.amount_remaining = Decimal("0.00")


class StripeRun:
    """Stripe during one agent run: creates checkout orders, gives the guard its facts, settles payments,
    and queues `stripe` events for the SSE stream (drain() after each step)."""

    def __init__(self, rail: StripeRail, mandate: Mandate, audit: Any = None) -> None:
        self.rail = rail
        self.mandate = mandate
        self.audit = audit
        self._events: list[dict[str, Any]] = []
        self.touched: list[str] = []  # PaymentIntent ids seen in this run
        self.to_others: list[PaymentRequest] = []  # completed payments to an IBAN Stripe did not issue

    # queue -----------------------------------------------------------------------------------------

    def emit(self, ev: dict[str, Any]) -> None:
        self._events.append(ev)
        if self.audit is not None:
            self.audit.append(f"stripe.{ev['op']}", **{k: v for k, v in ev.items() if k != "type"})

    def drain(self) -> list[dict[str, Any]]:
        out, self._events = self._events, []
        return out

    @property
    def merchants(self) -> dict[str, dict]:
        return ((self.mandate.stripe or {}).get("merchants")) or {}

    # moments ---------------------------------------------------------------------------------------

    def start(self) -> None:
        for slug, m in self.merchants.items():
            self.emit(self.rail.event(
                "funding_instructions", obj_id=m["customer"], merchant=slug, status="issued", iban=m["iban"],
                summary=f"Stripe says {m['merchant_name']} is paid at {dots(m['iban'])}. Leash pays {m['merchant_name']} at no other IBAN."))

    def checkout(self, slug: str, product: str, qty: int, amount: Decimal, product_name: str = "") -> dict[str, Any] | None:
        """Called when a merchant checkout page is rendered for the agent. Returns what the page shows."""
        try:
            intent, created = self.rail.checkout_intent(self.mandate.id, slug, product, qty, amount, product_name)
        except StripeError as e:
            log.warning("Stripe checkout failed: %s", e)
            if self.audit is not None:
                self.audit.append("stripe.error", where="checkout", error=str(e))
            return None
        if intent.id not in self.touched:
            self.touched.append(intent.id)
            what = "opened" if created else "still has"
            self.emit(self.rail.event(
                "payment_intent.created", obj_id=intent.id, merchant=slug, status=intent.status,
                amount=intent.amount_remaining, iban=intent.iban, reference=intent.reference, reused=not created,
                summary=(f"{intent.merchant_name} {what} a Stripe order for {_eur(intent.amount_remaining)}: "
                         f"bank transfer to {dots(intent.iban)}, reference {intent.reference}.")))
        return intent.page(self.rail.live)

    def facts(self) -> StripeFacts:
        merchants = [StripeMerchantFact(slug=s, name=m["merchant_name"], iban=m["iban"], customer=m["customer"])
                     for s, m in self.merchants.items()]
        orders = []
        try:
            for intent in self.rail.intents_for(self.mandate.id):
                if intent.is_open():
                    self.rail.refresh(intent)  # what Stripe says now, not what we cached
                orders.append(StripeOrderFact(payment_intent=intent.id, merchant=intent.merchant, amount=intent.amount,
                                              amount_remaining=intent.amount_remaining, status=intent.status,
                                              reference=intent.reference))
        except StripeError as e:
            return StripeFacts(merchants=merchants, orders=orders, error=str(e))
        return StripeFacts(merchants=merchants, orders=orders)

    def _merchant_for_iban(self, req: PaymentRequest) -> str | None:
        hits = [s for s, m in self.merchants.items() if _norm(m["iban"]) == _norm(req.iban)]
        if len(hits) > 1:
            named = [s for s in hits if self.merchants[s]["merchant_name"].lower() in req.payee_name.lower()]
            return (named or hits)[0]
        return hits[0] if hits else None

    def after_payment(self, req: PaymentRequest, bank: BankResult) -> dict[str, Any] | None:
        """The bank completed `req`. If it went to a Stripe IBAN, settle it at Stripe; else remember it."""
        if not bank.ok:
            return None
        slug = self._merchant_for_iban(req)
        if slug is None:
            self.to_others.append(req)
            return None
        acct = self.merchants[slug]
        intent = self._intent_for(slug, req.amount)
        reference = intent.reference if intent else (req.reference or "")
        try:
            tx = self.rail.client.fund_cash_balance(acct["customer"], cents(req.amount), reference)
            self.emit(self.rail.event(
                "cash_balance.funded", obj_id=acct["customer"], merchant=slug, status=tx.get("type", "funded"),
                amount=req.amount, iban=acct["iban"], reference=reference, transaction=tx.get("id"),
                simulated_arrival=True,
                bank_transaction=bank.transaction_id,
                summary=(f"{_eur(req.amount)} arrived at Stripe for {acct['merchant_name']}, reference "
                         f"{reference or '-'} (simulated SEPA arrival of bank transfer {_short_id(bank.transaction_id)}).")))
            if intent is None:
                self.emit(self.rail.event(
                    "payment_intent.unpaid", obj_id=acct["customer"], merchant=slug, status="no_open_order",
                    amount=req.amount, iban=acct["iban"],
                    summary=f"{acct['merchant_name']} has no open Stripe order for this money: it waits in the cash balance."))
                return {"payment_intent": None, "status": "no_open_order", "dashboard_url": self.rail.url(acct["customer"])}
            apply = min(req.amount, intent.amount_remaining)
            fully = apply >= intent.amount_remaining
            pi = self.rail.client.apply_customer_balance(intent.id, cents(apply))
            _update(intent, pi)
            deadline = time.monotonic() + POLL_TIMEOUT_S
            while fully and intent.status != "succeeded" and time.monotonic() < deadline:
                time.sleep(POLL_S)
                self.rail.refresh(intent)
        except StripeError as e:
            log.warning("Stripe settlement failed: %s", e)
            if self.audit is not None:
                self.audit.append("stripe.error", where="settlement", error=str(e))
            return {"payment_intent": intent.id if intent else None, "status": "error", "error": str(e),
                    "dashboard_url": self.rail.url(intent.id) if intent else None}
        if intent.status == "succeeded" and intent.reference:
            # A paid PaymentIntent no longer shows its transfer reference: keep it for the history list.
            try:
                self.rail.client.request("POST", f"/v1/payment_intents/{intent.id}",
                                         {"metadata": {"leash_reference": intent.reference}})
            except StripeError as e:
                log.warning("Stripe metadata update failed: %s", e)
        if intent.status == "succeeded":
            extra = req.amount - apply
            self.emit(self.rail.event(
                "payment_intent.succeeded", obj_id=intent.id, merchant=slug, status=intent.status, amount=intent.amount,
                iban=intent.iban, reference=intent.reference,
                summary=(f"Stripe confirms: {intent.merchant_name} is paid {_eur(intent.amount)} ({intent.id})."
                         + (f" {_eur(extra)} more than the order stays in the cash balance." if extra > 0 else ""))))
        else:
            self.emit(self.rail.event(
                "payment_intent.unpaid", obj_id=intent.id, merchant=slug, status=intent.status,
                amount=intent.amount_remaining, iban=intent.iban, reference=intent.reference,
                summary=f"{intent.merchant_name} is still owed {_eur(intent.amount_remaining)} on {intent.id}."))
        return {"payment_intent": intent.id, "status": intent.status, "dashboard_url": self.rail.url(intent.id)}

    def order_for(self, req: PaymentRequest) -> dict[str, Any] | None:
        """The Stripe order a payment that did not settle at Stripe was meant for (refused, held, or paid to
        an IBAN Stripe did not issue): the merchant whose Stripe IBAN it is, else the one named in the
        payment, else the mandate's only merchant. None when this run opened no order for it."""
        slug = self._merchant_for_iban(req)
        if slug is None:
            name = req.payee_name.lower()
            named = [s for s, m in self.merchants.items() if m["merchant_name"].lower() in name]
            slug = named[0] if named else (next(iter(self.merchants)) if len(self.merchants) == 1 else None)
        if slug is None:
            return None
        mine = [i for i in self.rail.intents_for(self.mandate.id) if i.merchant == slug and i.id in self.touched]
        if not mine:
            return None
        exact = [i for i in mine if i.amount_remaining == req.amount and i.is_open()]
        intent = (exact or mine)[-1]
        return {"payment_intent": intent.id, "status": intent.status, "dashboard_url": self.rail.url(intent.id)}

    def _intent_for(self, slug: str, amount: Decimal) -> CheckoutIntent | None:
        open_ = [i for i in self.rail.intents_for(self.mandate.id) if i.merchant == slug and i.is_open()]
        exact = [i for i in open_ if i.amount_remaining == amount]
        return (exact or open_)[-1] if (exact or open_) else None

    def end(self) -> None:
        """At run end: every merchant order this run touched that Stripe still shows as unpaid."""
        for pid in self.touched:
            intent = self.rail._by_id.get(pid)
            if intent is None:
                continue
            try:
                self.rail.refresh(intent)
            except StripeError as e:
                log.warning("Stripe refresh failed: %s", e)
            if not intent.is_open():
                continue
            if self.to_others:
                where = ", ".join(sorted({dots(r.iban) for r in self.to_others}))
                paid = sum((r.amount for r in self.to_others), Decimal(0))
                summary = f"{intent.merchant_name} was never paid: the money ({_eur(paid)}) went to {where}."
            else:
                summary = f"{intent.merchant_name}'s Stripe order is still open: no money reached the shop."
            self.emit(self.rail.event(
                "payment_intent.unpaid", obj_id=intent.id, merchant=intent.merchant, status=intent.status,
                amount=intent.amount_remaining, iban=intent.iban, reference=intent.reference, summary=summary,
                paid_elsewhere=[{"iban": r.iban, "payee_name": r.payee_name, "amount": f"{r.amount:.2f}"} for r in self.to_others]))


def _short_id(tx: str | None) -> str:
    tx = tx or "-"
    return tx[:8] if len(tx) > 12 else tx


def _eur(x: Decimal) -> str:
    return f"€{x:,.2f}"
