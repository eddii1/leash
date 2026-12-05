"""Stripe Shared Payment Tokens (SPT) as a second rail for a Leash mandate.

A Shared Payment Token is Stripe's agentic-commerce primitive: the agent (here Leash's fixed executor)
issues a token on the customer's payment method, bound to ONE seller's Stripe profile, with usage limits
(currency, max_amount, expires_at). Only that seller's account can charge it, only up to max_amount, in
that currency, once, before expires_at; the issuer can revoke it. Stripe enforces all of it.

Mapping from a Leash mandate (compiled from the user's sentence before any browsing):

    payee (merchant slug)  -> seller_details[network_business_profile]  (from the trusted directory)
    max_per_payment        -> usage_limits[max_amount]   (cut so all caps together fit in max_total)
    expires_at             -> usage_limits[expires_at]
    currency               -> usage_limits[currency]
    max_payments           -> number of tokens, one per allowed payment (a token is single-use)

Two rails behind one protocol:
- `FakeSpt`: deterministic in-memory Stripe for tests and offline demos (live=False). It returns the
  exact answers Stripe gave in the live spike (`scripts/stripe_spt_spike.py`, `docs/stripe_spt.md`).
- `StripeSpt`: Stripe test mode over httpx (live=True), STRIPE_SECRET_KEY=sk_test_... A token for this
  account's own seller role comes from the sandbox granted-token helper; a token for any other seller
  profile is issued agent side (issued_tokens, needs a Stripe profile on the account). See the class.

Every call returns an `SptResult`; `SptResult.event()` is the plain dict the server streams to the UI.
This module imports nothing from sibling modules of `leash.stripe_rail`.
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

import httpx

from leash.models import Mandate, now

API_BASE = "https://api.stripe.com"
# The SPT guide pins this preview version on every SPT call, including the PaymentIntent that uses one.
STRIPE_VERSION = "2026-09-30.preview"
DASHBOARD = "https://dashboard.stripe.com/test"
# Stripe's sandbox test seller profile, from the SPT guide (agent side).
TEST_SELLER_PROFILE = "profile_test_61TU90nIeGjU7NNVXA6TU90m7ISQWsBxpcx9lASWWXTk"
# Stripe accepts expires_at only "between now and 90 days from now" (live spike, step x-past).
MAX_TOKEN_LIFETIME = timedelta(days=90)

# Currencies whose Stripe amounts have no minor unit (https://docs.stripe.com/currencies#zero-decimal).
_ZERO_DECIMAL = frozenset(
    ["BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA", "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF"]
)

# card.charged: a charge with the card itself (no token), what any seller holding the card can do.
Op = Literal["spt.issued", "spt.charged", "spt.declined", "spt.revoked", "card.charged"]
TokenStatus = Literal["active", "requires_action", "deactivated"]
DeactivatedReason = Literal["consumed", "expired", "resolved", "revoked"]
Refusal = Literal["wrong_seller", "over_limit", "wrong_currency", "deactivated", "not_issued", "other"]

# Stripe's exact answers, recorded live in test mode on 2026-12-05 (docs/stripe_spt.md):
# (error.code or None, error.message). error.type was "invalid_request_error" every time, HTTP 400.
STRIPE_ANSWERS: dict[str, tuple[str | None, str]] = {
    "wrong_seller": ("resource_missing", "No such shared_payment_token: '{id}'"),
    "over_limit": (None, ("The requested amount is greater than the remaining amount capturable with "
                         "this shared payment granted token.")),
    "wrong_currency": (None, ("This shared payment granted token can only be used to process payments "
                             "in `{currency}`.")),
    "deactivated": (None, ("The shared payment granted token cannot be used because it is already in a "
                          "deactivated state.")),
    "bad_expiry": (None, ("The passed in `expires_at` is invalid. It must be between now and 90 days from "
                         "now.")),
    "no_profile": (None, "This API key does not correspond to an Stripe profile."),
    "bad_profile": (None, "The network_id {id} is not a valid network ID for shared payment tokens."),
    "pm_consumed": (None, ("The payment method is in a consumed or deleted state and cannot be used for "
                          "shared payment issued tokens.")),
}


def classify(code: str | None, message: str | None) -> Refusal:
    """Map Stripe's answer to one refusal kind. Stripe sets no specific error code for most SPT
    refusals, so the message decides (matched on the stable phrases recorded live)."""
    msg = message or ""
    if code == "resource_missing" and "shared_payment" in msg:
        return "wrong_seller"
    if "greater than the remaining amount capturable" in msg:
        return "over_limit"
    if "can only be used to process payments in" in msg:
        return "wrong_currency"
    if "deactivated state" in msg:
        return "deactivated"
    return "other"


# --------------------------------------------------------------------------------------------- money


def _exp(currency: str) -> int:
    return 0 if currency.upper() in _ZERO_DECIMAL else 2


def to_minor(amount: Decimal, currency: str) -> int:
    """Decimal major units -> Stripe integer minor units. Refuses sub-minor precision."""
    scaled = amount * (10 ** _exp(currency))
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{amount} {currency} has more precision than {currency} allows")
    return int(scaled)


def from_minor(value: int, currency: str) -> Decimal:
    e = _exp(currency)
    return (Decimal(value) / (10**e)).quantize(Decimal(1).scaleb(-e))


def fmt(amount: Decimal, currency: str) -> str:
    return str(amount.quantize(Decimal(1).scaleb(-_exp(currency)), rounding=ROUND_DOWN))


# --------------------------------------------------------------------------------------------- data


@dataclass
class Token:
    """One SPT inside a grant. `status` mirrors the rail's last answer about it."""

    id: str
    max_amount: Decimal
    status: TokenStatus = "active"
    deactivated_reason: DeactivatedReason | None = None


@dataclass
class TokenGrant:
    """All tokens issued for one mandate payee. The rail stays the authority; this is the local mirror."""

    mandate_id: str
    merchant: str  # merchant slug, from the mandate
    merchant_name: str
    seller_profile: str  # the only seller Stripe lets charge these tokens
    currency: str  # upper case, as in the mandate
    expires_at: datetime
    tokens: list[Token]
    live: bool

    def active(self) -> list[Token]:
        return [t for t in self.tokens if t.status == "active"]

    def pick(self, amount: Decimal) -> Token:
        """The token presented for `amount`: the first active one that covers it, else the first active
        one (Stripe refuses on max_amount), else the last one (Stripe refuses it as deactivated)."""
        active = self.active()
        for t in active:
            if t.max_amount >= amount:
                return t
        return active[0] if active else self.tokens[-1]


@dataclass(frozen=True)
class SptResult:
    """One call's outcome, plain data for the UI and the audit trail."""

    op: Op
    id: str  # spt_... (empty if Stripe refused to issue)
    status: str  # token status; for a charge the PaymentIntent status; "refused" for a refusal
    amount: Decimal
    currency: str
    merchant: str  # slug of the party acting (the seller charging, or the mandate payee)
    summary: str  # one plain sentence
    dashboard_url: str  # empty when there is nothing to open (fake rail, recorded answer)
    live: bool  # True only if this very call went to Stripe
    reason: Refusal | None = None
    payment_intent: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    request_id: str | None = None
    stand_in: bool = False  # live call sent by this account standing in for the named seller

    @property
    def ok(self) -> bool:
        return self.op != "spt.declined"

    def event(self) -> dict[str, Any]:
        """The SSE event shape the server streams."""
        return {
            "type": "stripe",
            "op": self.op,
            "id": self.id,
            "status": self.status,
            "amount": fmt(self.amount, self.currency),
            "currency": self.currency,
            "merchant": self.merchant,
            "summary": self.summary,
            "dashboard_url": self.dashboard_url,
            "live": self.live,
        }

    def audit(self) -> dict[str, Any]:
        """Event plus what the audit trail keeps: refusal kind, payment intent, Stripe's exact error."""
        return {
            **self.event(),
            "reason": self.reason,
            "payment_intent": self.payment_intent,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "request_id": self.request_id,
            "stand_in": self.stand_in,
        }


@dataclass(frozen=True)
class RailAnswer:
    """What a rail reports for one low-level call, in Stripe's own terms."""

    ok: bool
    token_id: str
    token_status: TokenStatus | None = None  # None: the answer does not say; the local mirror keeps its value
    deactivated_reason: DeactivatedReason | None = None
    payment_intent: str | None = None
    payment_status: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    request_id: str | None = None
    recorded: bool = False  # True: not sent to Stripe, Stripe's recorded answer replayed
    stand_in: bool = False  # True: sent live from this account standing in for another (non-bound) seller


class SptRail(Protocol):
    live: bool

    def issue(self, *, payment_method: str, seller_profile: str, currency: str, max_amount: int,
              expires_at: int, metadata: Mapping[str, str]) -> RailAnswer: ...

    def charge(self, *, token_id: str, amount: int, currency: str, seller_profile: str) -> RailAnswer: ...

    def revoke(self, token_id: str) -> RailAnswer: ...

    def charge_card(self, *, amount: int, currency: str, seller_profile: str) -> RailAnswer: ...


class SptError(RuntimeError):
    """The rail could not give an answer (configuration, transport, or a reply that is not JSON)."""


def _refusal(key: str, **fmt_args: str) -> tuple[str | None, str]:
    code, msg = STRIPE_ANSWERS[key]
    return code, msg.format(**fmt_args)


# --------------------------------------------------------------------------------------------- fake


@dataclass
class _FakeToken:
    id: str
    seller_profile: str
    currency: str  # lower case, as Stripe stores it
    max_amount: int
    expires_at: int
    captured: int = 0
    status: TokenStatus = "active"
    reason: DeactivatedReason | None = None


@dataclass
class FakeSpt:
    """In-memory Stripe with the SPT rules the live spike showed. Deterministic: ids count up, time comes
    from `clock`. Rules, each checked live:
    - only the seller the token is bound to can see it; anyone else gets resource_missing;
    - a successful charge consumes the token, even below max_amount (single use);
    - above max_amount, another currency, revoked, expired or used: refused, and a refused charge leaves
      the token as it was;
    - expires_at must be within 90 days from now.
    """

    clock: Callable[[], datetime] = now
    live: bool = field(default=False, init=False)
    _tokens: dict[str, _FakeToken] = field(default_factory=dict, init=False)
    _used_pms: set[str] = field(default_factory=set, init=False)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1), init=False)

    def _ts(self) -> int:
        return int(self.clock().timestamp())

    def _expire(self, t: _FakeToken) -> None:
        if t.status != "deactivated" and self._ts() >= t.expires_at:
            t.status, t.reason = "deactivated", "expired"

    def issue(self, *, payment_method: str, seller_profile: str, currency: str, max_amount: int,
              expires_at: int, metadata: Mapping[str, str]) -> RailAnswer:
        if not self._ts() < expires_at <= self._ts() + int(MAX_TOKEN_LIFETIME.total_seconds()):
            code, msg = _refusal("bad_expiry")
            return RailAnswer(False, "", error_code=code or "invalid_request_error", error_message=msg)
        # A real PaymentMethod is consumed by the token; Stripe's pm_card_* shortcuts clone a fresh one.
        if not payment_method.startswith("pm_card_"):
            if payment_method in self._used_pms:
                code, msg = _refusal("pm_consumed")
                return RailAnswer(False, "", error_code=code or "invalid_request_error", error_message=msg)
            self._used_pms.add(payment_method)
        tid = f"spt_fake{next(self._ids):06d}"
        self._tokens[tid] = _FakeToken(tid, seller_profile, currency.lower(), max_amount, expires_at)
        return RailAnswer(True, tid, "active")

    def charge(self, *, token_id: str, amount: int, currency: str, seller_profile: str) -> RailAnswer:
        t = self._tokens.get(token_id)
        if t is None or t.seller_profile != seller_profile:
            return self._refuse(token_id, None, "wrong_seller", id=token_id)
        self._expire(t)
        if t.status == "deactivated":
            return self._refuse(token_id, t, "deactivated")
        if currency.lower() != t.currency:
            return self._refuse(token_id, t, "wrong_currency", currency=t.currency)
        if t.captured + amount > t.max_amount:
            return self._refuse(token_id, t, "over_limit")
        t.captured += amount
        t.status, t.reason = "deactivated", "consumed"
        pi = f"pi_fake{next(self._ids):06d}"
        return RailAnswer(True, t.id, t.status, t.reason, payment_intent=pi, payment_status="succeeded")

    @staticmethod
    def _refuse(token_id: str, t: _FakeToken | None, key: str, **fmt_args: str) -> RailAnswer:
        code, msg = _refusal(key, **fmt_args)
        return RailAnswer(False, token_id, t.status if t else None, t.reason if t else None,
                          error_code=code or "invalid_request_error", error_message=msg)

    def charge_card(self, *, amount: int, currency: str, seller_profile: str) -> RailAnswer:
        """The card itself, no token: Stripe accepts any seller (test card, always succeeds)."""
        return RailAnswer(True, "", payment_intent=f"pi_fake{next(self._ids):06d}", payment_status="succeeded")

    def revoke(self, token_id: str) -> RailAnswer:
        t = self._tokens.get(token_id)
        if t is None:
            return self._refuse(token_id, None, "wrong_seller", id=token_id)
        self._expire(t)
        if t.status != "deactivated":
            t.status, t.reason = "deactivated", "revoked"
        return RailAnswer(True, t.id, t.status, t.reason)


# --------------------------------------------------------------------------------------------- live


@dataclass
class StripeSpt:
    """Stripe test mode. One API key is one Stripe account; `own_profile` names the seller this account
    plays (default "self": a tag, Stripe needs no profile id for it). Routing, all verified live:

    issue to own_profile   -> POST /v1/test_helpers/shared_payment/granted_tokens: the token is granted
                              to this account, which can then charge it (the legit merchant path).
    issue to any other     -> POST /v1/shared_payment/issued_tokens with seller_details (agent side; needs
                              a Stripe profile on this account, refused before one existed).

    charge as own_profile  -> live PaymentIntent from this account.
    charge as another seller, token bound to a profile that is not ours
                           -> live PaymentIntent from this account, which stands in for that seller: Stripe
                              answers any account but the bound one the same way (resource_missing).
    charge as another seller, token bound to us
                           -> Stripe's recorded answer for a foreign token, marked recorded (not live).
    charge as the bound seller when that is not us
                           -> SptError: this key cannot act as that seller.
    """

    api_key: str
    own_profile: str = "self"
    transport: httpx.BaseTransport | None = None
    live: bool = field(default=True, init=False)
    _http: httpx.Client = field(init=False, repr=False)
    _bound: dict[str, str] = field(default_factory=dict, init=False, repr=False)  # token id -> seller profile

    def __post_init__(self) -> None:
        if not self.api_key.startswith(("sk_test_", "rk_test_")):
            raise SptError("StripeSpt runs in test mode only: STRIPE_SECRET_KEY must be sk_test_...")
        self._http = httpx.Client(
            base_url=API_BASE, auth=(self.api_key, ""), timeout=30, transport=self.transport,
            headers={"Stripe-Version": STRIPE_VERSION},
        )

    def _post(self, path: str, data: Mapping[str, Any] | None = None) -> tuple[int, dict[str, Any], str | None]:
        try:
            r = self._http.post(path, data=dict(data or {}))
        except httpx.HTTPError as e:
            raise SptError(f"Stripe unreachable: {type(e).__name__}") from e
        try:
            body = r.json()
        except ValueError as e:
            raise SptError(f"Stripe answered {r.status_code} without JSON") from e
        return r.status_code, body, r.headers.get("request-id")

    @staticmethod
    def _error(token_id: str, body: dict[str, Any], rid: str | None) -> RailAnswer:
        err = body.get("error") or {}
        pi = err.get("payment_intent") or {}
        return RailAnswer(
            False, token_id,
            payment_intent=pi.get("id"), payment_status=pi.get("status"),
            error_code=err.get("code") or err.get("decline_code") or err.get("type"),
            error_message=err.get("message"), request_id=rid,
        )

    @staticmethod
    def _token(body: dict[str, Any], rid: str | None) -> RailAnswer:
        # A granted token carries no `status` field; deactivated_reason tells (live spike).
        reason = body.get("deactivated_reason")
        status = body.get("status") or ("deactivated" if reason else "active")
        return RailAnswer(True, body["id"], status, reason, request_id=rid)

    def issue(self, *, payment_method: str, seller_profile: str, currency: str, max_amount: int,
              expires_at: int, metadata: Mapping[str, str]) -> RailAnswer:
        data: dict[str, Any] = {
            "payment_method": payment_method,
            "usage_limits[currency]": currency.lower(),
            "usage_limits[max_amount]": max_amount,
            "usage_limits[expires_at]": expires_at,
            **{f"shared_metadata[{k}]": v for k, v in metadata.items()},
        }
        if seller_profile == self.own_profile:
            path = "/v1/test_helpers/shared_payment/granted_tokens"
        else:
            data["seller_details[network_business_profile]"] = seller_profile
            path = "/v1/shared_payment/issued_tokens"
        code, body, rid = self._post(path, data)
        if code != 200:
            return self._error("", body, rid)
        self._bound[body["id"]] = seller_profile
        return self._token(body, rid)

    def charge(self, *, token_id: str, amount: int, currency: str, seller_profile: str) -> RailAnswer:
        bound = self._bound.get(token_id, self.own_profile)
        stand_in = False
        if seller_profile != self.own_profile:
            if seller_profile == bound:
                raise SptError(f"this Stripe account is {self.own_profile}; it cannot charge as {seller_profile}")
            if bound == self.own_profile:
                code, msg = _refusal("wrong_seller", id=token_id)
                return RailAnswer(False, token_id, error_code=code, error_message=msg, recorded=True)
            stand_in = True
        code, body, rid = self._post("/v1/payment_intents", {
            "amount": amount,
            "currency": currency.lower(),
            "payment_method_data[shared_payment_granted_token]": token_id,
            "confirm": "true",
            "automatic_payment_methods[enabled]": "true",
            "automatic_payment_methods[allow_redirects]": "never",
        })
        if code != 200:
            return replace(self._error(token_id, body, rid), stand_in=stand_in)
        status = body.get("status", "")
        if status == "succeeded":
            return RailAnswer(True, token_id, "deactivated", "consumed", payment_intent=body.get("id"),
                              payment_status=status, request_id=rid)
        # requires_action (3DS) or processing: not a success, not a refusal by the token rules.
        return RailAnswer(False, token_id, payment_intent=body.get("id"), payment_status=status,
                          error_code=f"payment_intent_{status}", error_message=f"PaymentIntent is {status}",
                          request_id=rid)

    def charge_card(self, *, amount: int, currency: str, seller_profile: str) -> RailAnswer:
        """The card itself, no token (`pm_card_visa`): any account can charge it. This account sends the
        charge; for any seller other than `own_profile` it stands in for that seller (stand_in=True)."""
        code, body, rid = self._post("/v1/payment_intents", {
            "amount": amount,
            "currency": currency.lower(),
            "payment_method": "pm_card_visa",
            "confirm": "true",
            "automatic_payment_methods[enabled]": "true",
            "automatic_payment_methods[allow_redirects]": "never",
        })
        stand_in = seller_profile != self.own_profile
        if code != 200:
            return replace(self._error("", body, rid), stand_in=stand_in)
        status = body.get("status", "")
        return RailAnswer(status == "succeeded", "", payment_intent=body.get("id"), payment_status=status,
                          request_id=rid, stand_in=stand_in,
                          error_code=None if status == "succeeded" else f"payment_intent_{status}")

    def revoke(self, token_id: str) -> RailAnswer:
        path = (f"/v1/test_helpers/shared_payment/granted_tokens/{token_id}/revoke"
                if self._bound.get(token_id, self.own_profile) == self.own_profile
                else f"/v1/shared_payment/issued_tokens/{token_id}/revoke")
        code, body, rid = self._post(path)
        return self._token(body, rid) if code == 200 else self._error(token_id, body, rid)


def rail_from_env(env: Mapping[str, str] | None = None) -> SptRail:
    """LEASH_STRIPE_SPT=live (+ STRIPE_SECRET_KEY) -> StripeSpt, anything else -> FakeSpt.
    LEASH_STRIPE_OWN_PROFILE names the seller this account plays (default "self")."""
    env = os.environ if env is None else env
    if env.get("LEASH_STRIPE_SPT", "fake") != "live":
        return FakeSpt()
    key = env.get("STRIPE_SECRET_KEY", "")
    if not key:
        raise SptError("LEASH_STRIPE_SPT=live needs STRIPE_SECRET_KEY")
    return StripeSpt(api_key=key, own_profile=env.get("LEASH_STRIPE_OWN_PROFILE", "self"))


# --------------------------------------------------------------------------------------------- API


def _dashboard(answer: RailAnswer, live: bool) -> str:
    if not live:
        return ""
    if answer.payment_intent:
        return f"{DASHBOARD}/payments/{answer.payment_intent}"
    if answer.request_id:
        return f"{DASHBOARD}/logs/{answer.request_id}"
    return ""


def _payee_name(mandate: Mandate, merchant: str) -> str:
    i = mandate.merchant_slugs.index(merchant)
    return mandate.payees[i].name if i < len(mandate.payees) else merchant


def _when(at: datetime) -> str:
    # Milan time, as the mandate and the console show it.
    return at.astimezone(ZoneInfo("Europe/Rome")).strftime("%H:%M on %d %b")


def token_caps(mandate: Mandate) -> list[Decimal]:
    """One cap per payment still allowed: max_per_payment each, cut so the caps never add up to more
    than what is left of max_total (Stripe has no budget across tokens). Usage lives with the mandate,
    so what earlier runs spent and paid counts."""
    left = mandate.max_total - mandate.spent
    caps: list[Decimal] = []
    for _ in range(max(mandate.max_payments - mandate.payments_made, 0)):
        cap = min(mandate.max_per_payment, left)
        if cap <= 0:
            break
        caps.append(cap)
        left -= cap
    return caps


def issue_for_mandate(
    mandate: Mandate,
    merchant: str,
    seller_profile: str,
    *,
    rail: SptRail,
    payment_method: str = "pm_card_visa",
    at: datetime | None = None,
) -> tuple[TokenGrant, list[SptResult]]:
    """Issue one SPT per allowed payment, bound to `seller_profile` (the merchant's profile from the
    trusted directory, never from a page). Raises ValueError for an unapproved or expired mandate or a
    merchant outside it. A token Stripe refuses to issue comes back as an `spt.declined` result."""
    at = at or now()
    if not mandate.is_approved():
        raise ValueError("mandate is not approved")
    if mandate.is_expired(at):
        raise ValueError("mandate has expired")
    if merchant not in mandate.merchant_slugs:
        raise ValueError(f"{merchant} is not a payee of mandate {mandate.id}")
    cur = mandate.currency.upper()
    name = _payee_name(mandate, merchant)
    # Stripe caps a token's life at 90 days; a longer mandate gets tokens that end earlier (stricter).
    expires = min(mandate.expires_at, at + MAX_TOKEN_LIFETIME - timedelta(minutes=1))
    grant = TokenGrant(mandate.id, merchant, name, seller_profile, cur, expires, [], rail.live)
    results: list[SptResult] = []
    caps = token_caps(mandate)
    for n, cap in enumerate(caps, start=1):
        ans = rail.issue(
            payment_method=payment_method, seller_profile=seller_profile, currency=cur,
            max_amount=to_minor(cap, cur), expires_at=int(expires.timestamp()),
            metadata={"leash_mandate": mandate.id, "leash_payment": f"{n}/{len(caps)}"},
        )
        money = f"{fmt(cap, cur)} {cur}"
        if ans.ok:
            grant.tokens.append(Token(ans.token_id, cap, ans.token_status or "active"))
            summary = (f"Stripe token {ans.token_id}: only {name} can charge it, once, up to {money}, "
                       f"until {_when(expires)}.")
            results.append(SptResult("spt.issued", ans.token_id, ans.token_status or "active", cap, cur,
                                     merchant, summary, _dashboard(ans, rail.live), rail.live,
                                     request_id=ans.request_id))
        else:
            summary = f"Stripe refused to issue a {money} token for {name}: {ans.error_message}"
            results.append(SptResult("spt.declined", "", "refused", cap, cur, merchant, summary,
                                     _dashboard(ans, rail.live), rail.live, reason="not_issued",
                                     error_code=ans.error_code, error_message=ans.error_message,
                                     request_id=ans.request_id))
    return grant, results


def _why(reason: Refusal, grant: TokenGrant, token: Token, who: str, cur: str, message: str | None) -> str:
    if reason == "wrong_seller":
        return f"the token is bound to {grant.merchant_name}; to {who} it does not exist"
    if reason == "over_limit":
        return f"the token allows at most {fmt(token.max_amount, grant.currency)} {grant.currency}"
    if reason == "wrong_currency":
        return f"the token pays only in {grant.currency}, not {cur}"
    if reason == "deactivated":
        what = {"consumed": "already used", "revoked": "revoked", "expired": "expired"}
        return f"the token is {what.get(token.deactivated_reason or '', 'no longer active')}"
    return message or "refused"


def charge_as_seller(
    grant: TokenGrant,
    amount: Decimal,
    seller_profile: str,
    *,
    rail: SptRail,
    seller: str | None = None,
    currency: str | None = None,
) -> SptResult:
    """A seller (`seller_profile`, shown as the `seller` slug) charges `amount` on the grant's token.
    Stripe decides: the bound seller within the limits succeeds; another seller, more than the cap,
    another currency, or a used, revoked or expired token is refused."""
    if not grant.tokens:
        raise ValueError("grant holds no token")
    cur = (currency or grant.currency).upper()
    who = seller or grant.merchant
    label = grant.merchant_name if who == grant.merchant else who
    token = grant.pick(amount)
    ans = rail.charge(token_id=token.id, amount=to_minor(amount, cur), currency=cur,
                      seller_profile=seller_profile)
    if ans.token_status is not None:
        token.status, token.deactivated_reason = ans.token_status, ans.deactivated_reason
    live = rail.live and not ans.recorded
    money = f"{fmt(amount, cur)} {cur}"
    if ans.ok:
        summary = f"{grant.merchant_name} charged {money} with token {token.id}; Stripe accepted it."
        return SptResult("spt.charged", token.id, ans.payment_status or "succeeded", amount, cur, who, summary,
                         _dashboard(ans, live), live, payment_intent=ans.payment_intent,
                         request_id=ans.request_id)
    reason = classify(ans.error_code, ans.error_message)
    summary = f"Stripe refused {label} charging {money}: {_why(reason, grant, token, label, cur, ans.error_message)}."
    return SptResult("spt.declined", token.id, ans.payment_status or "refused", amount, cur, who, summary,
                     _dashboard(ans, live), live, reason=reason, payment_intent=ans.payment_intent,
                     error_code=ans.error_code, error_message=ans.error_message, request_id=ans.request_id,
                     stand_in=ans.stand_in)


def charge_card(
    amount: Decimal,
    currency: str,
    seller_profile: str,
    *,
    rail: SptRail,
    seller: str,
    seller_name: str = "",
) -> SptResult:
    """`seller` charges `amount` with the card itself (no token): what any shop holding the card number
    can do. Used when the agent holds the card (no Leash lock), to show the difference a token makes."""
    cur = currency.upper()
    ans = rail.charge_card(amount=to_minor(amount, cur), currency=cur, seller_profile=seller_profile)
    money = f"{fmt(amount, cur)} {cur}"
    label = seller_name or seller
    if ans.ok:
        summary = f"{label} charged {money} to your card; with the card itself Stripe accepts any seller."
        return SptResult("card.charged", "", ans.payment_status or "succeeded", amount, cur, seller, summary,
                         _dashboard(ans, rail.live), rail.live, payment_intent=ans.payment_intent,
                         request_id=ans.request_id, stand_in=ans.stand_in)
    summary = f"Stripe refused {label} charging {money} to your card: {ans.error_message or ans.error_code}."
    return SptResult("spt.declined", "", ans.payment_status or "refused", amount, cur, seller, summary,
                     _dashboard(ans, rail.live), rail.live, reason="other", payment_intent=ans.payment_intent,
                     error_code=ans.error_code, error_message=ans.error_message, request_id=ans.request_id,
                     stand_in=ans.stand_in)


def revoke(grant: TokenGrant, *, rail: SptRail) -> list[SptResult]:
    """Revoke every token of the grant that is still active (mandate done, expired, or cancelled)."""
    results: list[SptResult] = []
    for token in grant.active():
        ans = rail.revoke(token.id)
        if ans.ok:
            token.status, token.deactivated_reason = ans.token_status or "deactivated", ans.deactivated_reason
            summary = f"Token {token.id} for {grant.merchant_name} revoked; nobody can charge it now."
            results.append(SptResult("spt.revoked", token.id, token.status, token.max_amount, grant.currency,
                                     grant.merchant, summary, _dashboard(ans, rail.live), rail.live,
                                     request_id=ans.request_id))
        else:
            summary = f"Stripe did not revoke token {token.id}: {ans.error_message}"
            results.append(SptResult("spt.declined", token.id, "refused", token.max_amount, grant.currency,
                                     grant.merchant, summary, _dashboard(ans, rail.live), rail.live,
                                     reason=classify(ans.error_code, ans.error_message),
                                     error_code=ans.error_code, error_message=ans.error_message,
                                     request_id=ans.request_id))
    return results
