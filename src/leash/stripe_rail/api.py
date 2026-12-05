"""A small Stripe REST client (httpx, form encoding) for the bank-transfer rail.

Only the endpoints Leash uses, each checked against docs.stripe.com on 2026-12-05 (see docs/stripe.md):

    GET  /v1/customers?email=..                                   find the (user, merchant) customer
    POST /v1/customers                                            create it (manual cash reconciliation)
    POST /v1/customers/{id}                                       update it
    POST /v1/customers/{id}/funding_instructions                  its EU bank-transfer IBAN
    POST /v1/payment_intents                                      create + confirm a customer_balance PI
    GET  /v1/payment_intents/{id}                                 read it back
    POST /v1/payment_intents/{id}/apply_customer_balance          apply arrived funds to it
    POST /v1/test_helpers/customers/{id}/fund_cash_balance        simulate the SEPA transfer arriving

The same client talks to the in-memory fake (`fake.py`) through an httpx transport, so the request
encoding is exercised in tests too. The secret key is only ever in the Authorization header: it is never
logged, never put in an error message, never returned.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

import httpx

from leash import paytrace
from leash.stripe_rail import calls

API_BASE = "https://api.stripe.com"
# Pinned so the parameter names below do not change under us. In this version PaymentIntent create takes
# `allowed_payment_method_types[]` (docs.stripe.com/api/payment_intents/create, 2026-12-05).
STRIPE_VERSION = "2026-11-18.endive"
DASHBOARD = "https://dashboard.stripe.com/test"
TIMEOUT_S = 20.0


class StripeError(RuntimeError):
    """A Stripe API error. `message` is Stripe's own text (it never contains the key)."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None,
                 type_: str | None = None, param: str | None = None, endpoint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.type = type_
        self.param = param
        self.endpoint = endpoint

    def __str__(self) -> str:
        bits = [f"{self.endpoint}: " if self.endpoint else "", self.message]
        if self.code:
            bits.append(f" [{self.code}]")
        if self.param:
            bits.append(f" (param {self.param})")
        return "".join(bits)


def form_encode(params: Mapping[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    """Stripe's form encoding: nested dicts as a[b][c]=v, lists as a[]=v (scalars) or a[0][k]=v (dicts),
    booleans as true/false. None values are skipped."""
    out: list[tuple[str, str]] = []
    for k, v in params.items():
        key = f"{prefix}[{k}]" if prefix else str(k)
        if v is None:
            continue
        if isinstance(v, Mapping):
            out.extend(form_encode(v, key))
        elif isinstance(v, (list, tuple)):
            for i, item in enumerate(v):
                if isinstance(item, Mapping):
                    out.extend(form_encode(item, f"{key}[{i}]"))
                else:
                    out.append((f"{key}[]", _scalar(item)))
        else:
            out.append((key, _scalar(v)))
    return out


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


class StripeClient:
    def __init__(self, api_key: str, *, base_url: str = API_BASE, transport: httpx.BaseTransport | None = None,
                 live: bool = True) -> None:
        if live and not api_key.startswith("sk_test_"):
            # Leash only ever runs against Stripe test mode.
            raise StripeError("STRIPE_SECRET_KEY must be a test-mode key (sk_test_...)")
        self.live = live
        self._http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=TIMEOUT_S,
            headers={"Authorization": f"Bearer {api_key}", "Stripe-Version": STRIPE_VERSION},
        )

    def close(self) -> None:
        self._http.close()

    def request(self, method: str, path: str, params: Mapping[str, Any] | None = None,
                idempotency_key: str | None = None) -> dict[str, Any]:
        encoded = form_encode(params or {})
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        sent_at = time.monotonic()
        try:
            if method == "GET":
                resp = self._http.get(path, params=encoded, headers=headers)
            else:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                resp = self._http.request(method, path, content=urlencode(encoded), headers=headers)
        except httpx.HTTPError as e:
            self._trace(method, path, encoded, None, {}, sent_at)
            raise StripeError(f"no answer from Stripe ({type(e).__name__})", endpoint=f"{method} {path}") from e
        try:
            body = resp.json()
        except ValueError:
            body = {}
        self._trace(method, path, encoded, resp.status_code, body, sent_at)
        if resp.status_code >= 400:
            err = (body or {}).get("error") or {}
            raise StripeError(err.get("message") or f"HTTP {resp.status_code}", status=resp.status_code,
                              code=err.get("code"), type_=err.get("type"), param=err.get("param"),
                              endpoint=f"{method} {path}")
        return body

    def _trace(self, method: str, path: str, encoded: list[tuple[str, str]], status: int | None, body: Any,
               sent_at: float) -> None:
        """Add the call to the current payment's trace and to an open `calls.recording` (no-ops otherwise).
        Never the key."""
        key = str(self._http.headers.get("Authorization", "")).removeprefix("Bearer ")
        dashboard = dashboard_url if self.live else (lambda _obj: None)
        paytrace.stripe_call(method, path, encoded, status, body, sent_at=sent_at, secrets=(key,), dashboard=dashboard)
        calls.record(method, path, encoded, status, body, sent_at=sent_at, secrets=(key,), dashboard=dashboard)

    # endpoints ---------------------------------------------------------------------------------

    def find_customer(self, email: str) -> dict[str, Any] | None:
        # List by email is strongly consistent; search is not (docs: "don't use search in read-after-write").
        data = self.request("GET", "/v1/customers", {"email": email, "limit": 10}).get("data") or []
        return data[0] if data else None

    def create_customer(self, *, name: str, email: str, metadata: Mapping[str, str], idempotency_key: str) -> dict:
        return self.request("POST", "/v1/customers", {
            "name": name, "email": email, "metadata": dict(metadata),
            "cash_balance": {"settings": {"reconciliation_mode": "manual"}},
        }, idempotency_key=idempotency_key)

    def update_customer(self, customer: str, params: Mapping[str, Any]) -> dict:
        return self.request("POST", f"/v1/customers/{customer}", params)

    def funding_instructions(self, customer: str, country: str) -> dict:
        return self.request("POST", f"/v1/customers/{customer}/funding_instructions", {
            "funding_type": "bank_transfer", "currency": "eur",
            "bank_transfer": {"type": "eu_bank_transfer", "eu_bank_transfer": {"country": country}},
        })

    def create_bank_transfer_intent(self, *, amount_cents: int, customer: str, country: str, description: str,
                                    metadata: Mapping[str, str], idempotency_key: str) -> dict:
        return self.request("POST", "/v1/payment_intents", {
            "amount": amount_cents,
            "currency": "eur",
            "customer": customer,
            "allowed_payment_method_types": ["customer_balance"],
            "payment_method_data": {"type": "customer_balance"},
            "payment_method_options": {"customer_balance": {
                "funding_type": "bank_transfer",
                "bank_transfer": {"type": "eu_bank_transfer", "eu_bank_transfer": {"country": country}},
            }},
            "confirm": True,
            "description": description,
            "metadata": dict(metadata),
        }, idempotency_key=idempotency_key)

    def retrieve_payment_intent(self, pi: str) -> dict:
        return self.request("GET", f"/v1/payment_intents/{pi}")

    def apply_customer_balance(self, pi: str, amount_cents: int) -> dict:
        return self.request("POST", f"/v1/payment_intents/{pi}/apply_customer_balance",
                            {"amount": amount_cents, "currency": "eur"})

    def fund_cash_balance(self, customer: str, amount_cents: int, reference: str) -> dict:
        return self.request("POST", f"/v1/test_helpers/customers/{customer}/fund_cash_balance",
                            {"amount": amount_cents, "currency": "eur", "reference": reference})


def dashboard_url(obj_id: str) -> str:
    if obj_id.startswith("pi_"):
        return f"{DASHBOARD}/payments/{obj_id}"
    if obj_id.startswith("cus_"):
        return f"{DASHBOARD}/customers/{obj_id}"
    return DASHBOARD
