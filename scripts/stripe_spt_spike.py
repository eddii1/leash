"""Spike: does Stripe's Shared Payment Token (SPT) enforce what a Leash mandate says?

    uv run python scripts/stripe_spt_spike.py [--expiry-wait]

Needs STRIPE_SECRET_KEY (sk_test_...) in .env. Test mode only: the script refuses any other key.
Prints only ids, statuses and Stripe's exact error codes and messages, never the key.

Agent side (we issue the token):
  (a)  issue an SPT bound to a seller profile, with usage limits (currency, max_amount, expires_at)
  (d)  charge that token from our own account, which is NOT the seller it is bound to
  (d') charge a token granted to another Stripe account (the API reference's example token)
  (e1) revoke it as the issuer
Seller side (the sandbox test helper grants a token to our own account):
  (f)  create a granted token with the test helper
  (b)  charge it within max_amount
  (b2) charge the same token a second time (is an SPT single-use or a running budget?)
  (c)  charge a fresh token above max_amount
  (c2) charge a fresh token in another currency
  (e)  revoke a fresh token (test helper) and then charge it
  (x)  with --expiry-wait: a token that expires in a few seconds, charged after expiry
Optional env LEASH_STRIPE_OWN_PROFILE=profile_test_...: also (a') issue to our own profile and charge it.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from typing import Any

import httpx
from dotenv import load_dotenv

API = "https://api.stripe.com"
# The guide pins 2026-09-30.preview; the API reference examples use 2026-11-18.endive. Try both.
VERSIONS = ("2026-09-30.preview", "2026-11-18.endive")
TEST_SELLER_PROFILE = "profile_test_61TU90nIeGjU7NNVXA6TU90m7ISQWsBxpcx9lASWWXTk"
CURRENCY = "eur"
LIMIT = 2400  # 24.00 EUR, in cents


@dataclass
class Row:
    step: str
    call: str
    http: int
    answer: str


ROWS: list[Row] = []


def summarize(body: dict[str, Any]) -> str:
    """Ids, statuses and error fields only."""
    if "error" in body:
        e = body["error"]
        parts = [f"{k}={e[k]}" for k in ("type", "code", "decline_code", "param") if e.get(k)]
        parts.append(f'message="{e.get("message", "")}"')
        pi = e.get("payment_intent") or {}
        if pi:
            parts.append(f"payment_intent={pi.get('id')} status={pi.get('status')}")
        return " ".join(parts)
    keep = ("id", "object", "status", "livemode", "deactivated_reason", "amount", "currency")
    parts = [f"{k}={body[k]}" for k in keep if k in body and body[k] is not None]
    if isinstance(body.get("seller_details"), dict):
        parts.append(f"seller={body['seller_details'].get('network_business_profile')}")
    if isinstance(body.get("agent_details"), dict):
        parts.append(f"agent={body['agent_details'].get('network_business_profile')}")
    if isinstance(body.get("usage_limits"), dict):
        u = body["usage_limits"]
        parts.append(f"limits={u.get('max_amount')} {u.get('currency')} exp={u.get('expires_at')}")
    if isinstance(body.get("usage_details"), dict):
        cap = body["usage_details"].get("amount_captured") or {}
        parts.append(f"captured={cap.get('value')}")
    return " ".join(parts)


class Stripe:
    def __init__(self, key: str) -> None:
        self.http = httpx.Client(base_url=API, auth=(key, ""), timeout=30)
        self.version = VERSIONS[0]

    def call(self, step: str, method: str, path: str, data: dict[str, Any] | None = None,
             version: str | None = None) -> tuple[int, dict[str, Any]]:
        headers = {"Stripe-Version": version or self.version}
        r = self.http.request(method, path, data=data, headers=headers)
        try:
            body = r.json()
        except ValueError:
            body = {"error": {"message": r.text[:200]}}
        ROWS.append(Row(step, f"{method} {path}", r.status_code, summarize(body)))
        print(f"[{step}] {method} {path} -> {r.status_code} {summarize(body)}", flush=True)
        return r.status_code, body


def limits(expires_in: int = 3600, max_amount: int = LIMIT, currency: str = CURRENCY) -> dict[str, Any]:
    return {
        "usage_limits[currency]": currency,
        "usage_limits[max_amount]": max_amount,
        "usage_limits[expires_at]": int(time.time()) + expires_in,
    }


def charge(s: Stripe, step: str, spt: str, amount: int, currency: str = CURRENCY) -> tuple[int, dict[str, Any]]:
    return s.call(step, "POST", "/v1/payment_intents", {
        "amount": amount,
        "currency": currency,
        "payment_method_data[shared_payment_granted_token]": spt,
        "confirm": "true",
        # No redirect-based methods: keeps confirm=true from needing a return_url.
        "automatic_payment_methods[enabled]": "true",
        "automatic_payment_methods[allow_redirects]": "never",
    })


def granted(s: Stripe, step: str, **kw: Any) -> str | None:
    code, body = s.call(step, "POST", "/v1/test_helpers/shared_payment/granted_tokens",
                        {"payment_method": "pm_card_visa", **limits(**kw)})
    return body.get("id") if code == 200 else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expiry-wait", action="store_true", help="also test a token after its expires_at")
    args = ap.parse_args()

    load_dotenv()
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    if not key:
        print("STRIPE_SECRET_KEY is not set in .env")
        return 2
    if not key.startswith(("sk_test_", "rk_test_")):
        print("refusing: STRIPE_SECRET_KEY is not a test-mode key")
        return 2
    s = Stripe(key)

    code, acct = s.call("0", "GET", "/v1/account")
    print(f"    account country={acct.get('country')} default_currency={acct.get('default_currency')}")

    # --- agent side -------------------------------------------------------------------------
    # A PaymentMethod of our own to share (pm_card_visa is a shortcut that may not be accepted here).
    _, pm = s.call("a0", "POST", "/v1/payment_methods", {"type": "card", "card[token]": "tok_visa"})
    pm_id = pm.get("id", "pm_card_visa")
    issued_id = None
    for v in VERSIONS:
        code, body = s.call(f"a[{v}]", "POST", "/v1/shared_payment/issued_tokens", {
            "payment_method": pm_id,
            "seller_details[network_business_profile]": TEST_SELLER_PROFILE,
            **limits(),
        }, version=v)
        if code == 200:
            s.version = v
            issued_id = body["id"]
            break
    if issued_id is None:
        # Same call with the magic test PaymentMethod, in case the cloned card is the problem.
        code, body = s.call("a-pm_card_visa", "POST", "/v1/shared_payment/issued_tokens", {
            "payment_method": "pm_card_visa",
            "seller_details[network_business_profile]": TEST_SELLER_PROFILE,
            **limits(),
        })
        issued_id = body.get("id") if code == 200 else None
    # pm_card_visa: a real PaymentMethod is consumed by the token it was shared through.
    s.call("a-reuse-pm", "POST", "/v1/shared_payment/issued_tokens", {
        "payment_method": pm_id, "seller_details[network_business_profile]": TEST_SELLER_PROFILE, **limits()})
    s.call("a-badprofile", "POST", "/v1/shared_payment/issued_tokens", {
        "payment_method": "pm_card_visa",
        "seller_details[network_business_profile]": "profile_test_doesnotexist000000000000000",
        **limits(),
    })
    if issued_id:
        s.call("a-retrieve", "GET", f"/v1/shared_payment/issued_tokens/{issued_id}")
        charge(s, "d-wrong-seller", issued_id, 1000)
        s.call("e1-revoke", "POST", f"/v1/shared_payment/issued_tokens/{issued_id}/revoke")
        s.call("e1-retrieve", "GET", f"/v1/shared_payment/issued_tokens/{issued_id}")

    # (d') A token granted to ANOTHER seller account, presented by ours: the API reference's example
    # token belongs to Stripe's docs account. This is what a lookalike seller sees with a stolen token.
    charge(s, "d-foreign-token", "spt_1RgaZcFPC5QUO6ZCDVZuVA8q", 1000)

    own = os.environ.get("LEASH_STRIPE_OWN_PROFILE", "")
    if own:
        code, body = s.call("a'-own", "POST", "/v1/shared_payment/issued_tokens", {
            "payment_method": pm_id, "seller_details[network_business_profile]": own, **limits()})
        if code == 200:
            charge(s, "b'-own", body["id"], 1000)

    # --- seller side: sandbox test helper ---------------------------------------------------
    spt = None
    for v in ([s.version] if issued_id else list(VERSIONS)):
        s.version = v
        spt = granted(s, f"f[{v}]")
        if spt:
            break
    if spt:
        s.call("f-retrieve", "GET", f"/v1/shared_payment/granted_tokens/{spt}")
        charge(s, "b-within", spt, 1000)
        s.call("b-retrieve", "GET", f"/v1/shared_payment/granted_tokens/{spt}")
        charge(s, "b2-second-use", spt, 1000)
        s.call("b2-retrieve", "GET", f"/v1/shared_payment/granted_tokens/{spt}")
    spt = granted(s, "c-new")
    if spt:
        charge(s, "c-above-max", spt, LIMIT + 100)
        s.call("c-retrieve", "GET", f"/v1/shared_payment/granted_tokens/{spt}")
    spt = granted(s, "c2-new")
    if spt:
        charge(s, "c2-other-currency", spt, 1000, currency="usd")
    spt = granted(s, "e-new")
    if spt:
        s.call("e-revoke", "POST", f"/v1/test_helpers/shared_payment/granted_tokens/{spt}/revoke")
        charge(s, "e-after-revoke", spt, 1000)
    s.call("x-past", "POST", "/v1/test_helpers/shared_payment/granted_tokens",
           {"payment_method": "pm_card_visa", **limits(expires_in=-60)})
    if args.expiry_wait:
        spt = granted(s, "x-new", expires_in=20)
        if spt:
            time.sleep(25)
            charge(s, "x-after-expiry", spt, 1000)
            s.call("x-retrieve", "GET", f"/v1/shared_payment/granted_tokens/{spt}")

    print("\n| step | call | http | Stripe answer |\n|---|---|---|---|")
    for r in ROWS:
        print(f"| {r.step} | `{r.call}` | {r.http} | {r.answer} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
