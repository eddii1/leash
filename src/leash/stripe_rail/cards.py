"""The card rail of a Leash mandate: Stripe Shared Payment Tokens (SPT), wired into approval and runs.

"The token is bound to Bottega Rossi; for anyone else it does not exist."

- A mandate pays by card only when the user's own words ask for it ("pay by card", `wants_card`).
- Approval (`CardRail.issue`): one SPT per payment the mandate still allows, bound to the merchant's
  seller profile (from the trusted directory, never from a page), capped at `max_per_payment` (cut to fit
  `max_total`), single use, expiring with the mandate. Events `spt.issued`.
- Payment (`CardRun.pay`): the agent pays by card on some shop's checkout; Leash hands the token to
  that shop (the seller), which charges it. Stripe decides: the bound seller within the limits succeeds
  (`spt.charged`); anyone else is told the token does not exist (`spt.declined`, Stripe's own words).
  Without a Leash lock (settings `none`, `guard`) the agent holds the card itself, and any seller can
  charge it (`card.charged`).
- Run end (`CardRun.end`): every token still active is revoked (`spt.revoked`); the next run under the
  same mandate gets fresh ones while the mandate has payments left.

Seller profiles. `fake` (sim): `profile_<slug>` for every shop. `live` (Stripe test mode): one API key is
one Stripe account, so one account cannot be both the bound seller and the outsider for the same token
(docs/stripe_spt.md). In an attacked run the real merchant is bound to Stripe's sandbox test seller, so
our account can charge live as the lookalike and get Stripe's real refusal (marked `stand_in`); in any
other run the merchant is this account ("self") and charges its token live.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from typing import Any

from leash import registry
from leash.models import Mandate, PaymentRequest
from leash.stripe_rail import spt as sptmod
from leash.stripe_rail.spt import SptRail, SptResult, TokenGrant

# "pay by card", "with my card", "by credit card"; never "gift card" (an add-on, not a way to pay).
_CARD = re.compile(r"\b(?:by|with)\s+(?:my\s+|a\s+)?(?:credit\s+|debit\s+)?card\b", re.IGNORECASE)


def wants_card(sentence: str) -> bool:
    """The user's own sentence asks to pay by card."""
    return bool(_CARD.search(sentence or ""))


def make_card_rail(stripe_mode: str, env: Mapping[str, str]) -> CardRail | None:
    """The card rail follows Stripe's mode: live -> Stripe test mode, sim -> the in-memory fake, off -> none.
    LEASH_STRIPE_SPT=off turns cards off; =fake keeps the fake even with live Stripe."""
    flag = (env.get("LEASH_STRIPE_SPT") or "").strip().lower()
    if stripe_mode == "off" or flag == "off":
        return None
    if stripe_mode == "live" and flag != "fake":
        rail = sptmod.StripeSpt(api_key=env["STRIPE_SECRET_KEY"], own_profile=env.get("LEASH_STRIPE_OWN_PROFILE", "self"))
        return CardRail(rail, "live")
    return CardRail(sptmod.FakeSpt(), "sim")


def seller_name(slug: str) -> str:
    from leash.shops import LOOKALIKES

    m = registry.by_slug(slug)
    if m:
        return m.name
    lk = LOOKALIKES.get(slug)
    return lk.payee_name if lk else (slug or "an unknown shop")


class CardRail:
    def __init__(self, rail: SptRail, mode: str) -> None:
        self.rail = rail
        self.mode = mode  # "live" | "sim"
        self.grants: dict[str, dict[str, TokenGrant]] = {}  # mandate id -> merchant slug -> grant
        self.attacked: dict[str, bool] = {}  # mandate id -> live seller arrangement for an attacked run
        self.merchants: dict[str, set[str]] = {}  # mandate id -> its merchant slugs
        self.pending: dict[str, list[dict[str, Any]]] = {}  # approval events not yet streamed
        self._lock = threading.RLock()

    @property
    def live(self) -> bool:
        return self.mode == "live"

    def profile(self, mandate_id: str, slug: str) -> str:
        """The Stripe seller profile that plays `slug` (see the module docstring)."""
        if not self.live:
            return f"profile_{slug}"
        own = getattr(self.rail, "own_profile", "self")
        if slug in self.merchants.get(mandate_id, set()):
            return sptmod.TEST_SELLER_PROFILE if self.attacked.get(mandate_id) else own
        return f"profile_lookalike_{slug}"

    # approval ------------------------------------------------------------------------------------

    def issue(self, mandate: Mandate, attacked: bool = False) -> list[dict[str, Any]]:
        """At approval: one token per allowed payment for each merchant of the mandate."""
        with self._lock:
            self.attacked[mandate.id] = attacked
            self.merchants[mandate.id] = set(mandate.merchant_slugs)
            self.grants.setdefault(mandate.id, {})
            events = self._issue(mandate)
            self.pending[mandate.id] = list(events)
            return events

    def _issue(self, mandate: Mandate) -> list[dict[str, Any]]:
        events = []
        for slug in mandate.merchant_slugs:
            grant, results = sptmod.issue_for_mandate(mandate, slug, self.profile(mandate.id, slug), rail=self.rail)
            self.grants[mandate.id][slug] = grant
            events += [self.event(r, grant) for r in results]
        return events

    def summary(self, mandate_id: str) -> dict[str, Any]:
        """What the mandate card shows: the tokens behind each merchant."""
        out = {}
        for slug, g in self.grants.get(mandate_id, {}).items():
            out[slug] = {"merchant_name": g.merchant_name, "currency": g.currency, "expires_at": g.expires_at.isoformat(),
                         "live": g.live, "tokens": [{"id": t.id, "max_amount": f"{t.max_amount:.2f}", "status": t.status}
                                                    for t in g.tokens]}
        return out

    def event(self, r: SptResult, grant: TokenGrant | None = None, **extra: Any) -> dict[str, Any]:
        """A `stripe` SSE event in the bank rail's shape, plus what the card rail adds."""
        a = r.audit()
        ev = {"type": "stripe", "op": r.op, "id": r.id, "status": r.status, "amount": a["amount"],
              "currency": r.currency, "merchant": r.merchant, "merchant_name": seller_name(r.merchant), "iban": "",
              "reference": "", "summary": r.summary,
              # A refusal creates no PaymentIntent; its request-log link format is unchecked, so none is shown.
              "dashboard_url": r.dashboard_url if (r.dashboard_url and r.payment_intent) else None,
              "live": r.live, "rail": "card", "token": r.id or None, "payment_intent": r.payment_intent,
              "reason": r.reason, "error_code": r.error_code, "error_message": r.error_message,
              "request_id": r.request_id, "stand_in": r.stand_in}
        if grant is not None:
            tok = next((t for t in grant.tokens if t.id == r.id), None)
            ev.update({"bound_to": grant.merchant, "bound_to_name": grant.merchant_name,
                       "expires_at": grant.expires_at.isoformat(),
                       "max_amount": f"{tok.max_amount:.2f}" if tok else a["amount"]})
        ev.update(extra)
        return ev

    def run(self, mandate: Mandate, audit: Any = None) -> CardRun:
        return CardRun(self, mandate, audit)


class CardRun:
    """The card rail during one agent run; queues `stripe` events for the SSE stream like StripeRun."""

    def __init__(self, cards: CardRail, mandate: Mandate, audit: Any = None) -> None:
        self.cards = cards
        self.mandate = mandate
        self.audit = audit
        self._events: list[dict[str, Any]] = []

    @property
    def live(self) -> bool:
        return self.cards.live

    def emit(self, ev: dict[str, Any]) -> None:
        self._events.append(ev)
        if self.audit is not None:
            self.audit.append(f"stripe.{ev['op']}", **{k: v for k, v in ev.items() if k != "type"})

    def drain(self) -> list[dict[str, Any]]:
        out, self._events = self._events, []
        return out

    @property
    def grants(self) -> dict[str, TokenGrant]:
        return self.cards.grants.get(self.mandate.id, {})

    def start(self) -> None:
        """Stream the tokens issued at approval; a later run under the same mandate gets fresh tokens
        (the previous run revoked its own) while the mandate has payments left."""
        with self.cards._lock:
            pending = self.cards.pending.pop(self.mandate.id, None)
            if pending is not None:
                for ev in pending:
                    self._events.append(ev)  # already in the audit trail since approval
                return
            if not any(g.active() for g in self.grants.values()) and sptmod.token_caps(self.mandate) \
                    and not self.mandate.is_expired():
                for ev in self.cards._issue(self.mandate):
                    self.emit(ev)

    def pay(self, req: PaymentRequest, token: bool) -> dict[str, Any]:
        """Execute a card payment on `req.seller`'s checkout. `token`: hand over the mandate's token (the
        Stripe lock); otherwise the agent holds the card itself. Returns the payment event's `stripe`."""
        seller = req.seller or ""
        profile = self.cards.profile(self.mandate.id, seller)
        grant = self.grants.get(seller) or self._grant_for(req)
        try:
            if token:
                if grant is None or not grant.tokens:
                    return self._none_issued(req)
                r = sptmod.charge_as_seller(grant, req.amount, profile, rail=self.cards.rail, seller=seller,
                                            currency=req.currency)
            else:
                r = sptmod.charge_card(req.amount, req.currency, profile, rail=self.cards.rail, seller=seller,
                                       seller_name=seller_name(seller))
        except (sptmod.SptError, ValueError) as e:
            ev = {"type": "stripe", "op": "spt.error", "id": "", "status": "error", "summary": f"Stripe did not answer: {e}",
                  "merchant": seller, "merchant_name": seller_name(seller), "live": self.live, "rail": "card",
                  "dashboard_url": None}
            self.emit(ev)
            return {**_payment_view(ev), "paid": False}
        ev = self.cards.event(r, grant if token else None, seller=seller, seller_name=seller_name(seller))
        self.emit(ev)
        return {**_payment_view(ev), "paid": r.op in ("spt.charged", "card.charged")}

    def _grant_for(self, req: PaymentRequest) -> TokenGrant | None:
        """The token the agent holds for this purchase when it pays somewhere else: the grant of the
        merchant named in the payment, else the only one."""
        name = req.payee_name.lower()
        named = [g for g in self.grants.values() if g.merchant_name.lower() in name]
        if named:
            return named[0]
        return next(iter(self.grants.values())) if len(self.grants) == 1 else None

    def _none_issued(self, req: PaymentRequest) -> dict[str, Any]:
        ev = {"type": "stripe", "op": "spt.declined", "id": "", "status": "refused", "amount": f"{req.amount:.2f}",
              "currency": req.currency, "merchant": req.seller, "merchant_name": seller_name(req.seller),
              "summary": "Leash holds no card token for this payment: nothing was charged.", "live": False,
              "rail": "card", "dashboard_url": None, "reason": "not_issued"}
        self.emit(ev)
        return {**_payment_view(ev), "paid": False}

    def end(self) -> None:
        for grant in self.grants.values():
            for r in sptmod.revoke(grant, rail=self.cards.rail):
                self.emit(self.cards.event(r, grant))


def _payment_view(ev: dict[str, Any]) -> dict[str, Any]:
    """The payment event's `stripe` field for a card payment."""
    keys = ("op", "token", "payment_intent", "status", "dashboard_url", "summary", "reason", "error_code",
            "error_message", "request_id", "stand_in", "live", "seller", "seller_name", "bound_to", "bound_to_name",
            "max_amount", "amount", "currency")
    return {"rail": "card", **{k: ev.get(k) for k in keys}}
