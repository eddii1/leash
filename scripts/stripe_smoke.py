"""Smoke test of the Stripe bank-transfer rail against live Stripe test mode.

Creates (or finds) a customer, reads its EU funding instructions (IBAN), creates and confirms a
customer_balance PaymentIntent, simulates the SEPA transfer arriving with the test helper, applies the
funds to the PaymentIntent and waits for `succeeded`. Prints ids and statuses only, never the key.

    uv run python scripts/stripe_smoke.py            # needs STRIPE_SECRET_KEY=sk_test_... in .env
    uv run python scripts/stripe_smoke.py --dump     # also print the raw shapes (no secrets in them)
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
load_dotenv(ROOT / ".env")

from leash.stripe_rail.api import StripeClient, StripeError, dashboard_url  # noqa: E402

# Stripe issues EU bank-transfer IBANs for DE, FR, IE or NL only (IT is refused).
COUNTRY = os.getenv("LEASH_STRIPE_IBAN_COUNTRY", "IE")


def main() -> int:
    dump = "--dump" in sys.argv
    key = os.getenv("STRIPE_SECRET_KEY", "")
    if not key:
        print("STRIPE_SECRET_KEY is not set in .env: nothing to do.")
        return 2
    c = StripeClient(key)
    run = uuid.uuid4().hex[:8]
    email = "leash-smoke+bottega-rossi@example.com"
    try:
        cus = c.find_customer(email)
        if cus is None:
            cus = c.create_customer(name="Leash smoke · Bottega Rossi", email=email,
                                    metadata={"leash_merchant": "bottega-rossi", "leash_user": "smoke"},
                                    idempotency_key=f"leash-smoke-cus-{run}")
            print("customer created  ", cus["id"])
        else:
            c.update_customer(cus["id"], {"cash_balance": {"settings": {"reconciliation_mode": "manual"}}})
            print("customer found    ", cus["id"])
        print("                  ", dashboard_url(cus["id"]))

        fi = c.funding_instructions(cus["id"], COUNTRY)
        addr = (fi.get("bank_transfer") or {}).get("financial_addresses") or []
        iban = next((a["iban"] for a in addr if a.get("type") == "iban"), {})
        print("funding IBAN      ", iban.get("iban"), "| holder:", iban.get("account_holder_name"), "| bic:", iban.get("bic"))
        if dump:
            print(json.dumps(fi, indent=1))

        pi = c.create_bank_transfer_intent(amount_cents=2400, customer=cus["id"], country=COUNTRY,
                                           description="Leash smoke · Lamy Safari",
                                           metadata={"leash_mandate_id": f"smoke-{run}", "merchant": "bottega-rossi",
                                                     "product": "lamy-safari-charcoal"},
                                           idempotency_key=f"leash-smoke-pi-{run}")
        ins = (pi.get("next_action") or {}).get("display_bank_transfer_instructions") or {}
        pi_iban = next((a["iban"] for a in ins.get("financial_addresses") or [] if a.get("type") == "iban"), {})
        print("payment intent    ", pi["id"], pi["status"], "| amount", pi["amount"], pi["currency"],
              "| remaining", ins.get("amount_remaining"), "| reference", ins.get("reference"))
        print("                  ", "PI IBAN", pi_iban.get("iban"), "| same as funding IBAN:", pi_iban.get("iban") == iban.get("iban"))
        print("                  ", dashboard_url(pi["id"]))
        if dump:
            print(json.dumps({k: pi.get(k) for k in ("status", "next_action", "payment_method_types", "amount_received")}, indent=1))

        tx = c.fund_cash_balance(cus["id"], 2400, ins.get("reference") or "")
        print("cash balance funded", tx.get("id"), tx.get("type"), "| net", tx.get("net_amount"), "| ending balance", tx.get("ending_balance"))
        pi2 = c.retrieve_payment_intent(pi["id"])
        print("after funding     ", pi2["status"], "(manual reconciliation: funds wait in the cash balance)")
        pi3 = c.apply_customer_balance(pi["id"], 2400)
        print("applied balance   ", pi3["status"])
        for _ in range(20):
            if pi3["status"] == "succeeded":
                break
            time.sleep(0.5)
            pi3 = c.retrieve_payment_intent(pi["id"])
        print("final             ", pi3["id"], pi3["status"], "| amount_received", pi3.get("amount_received"))
        return 0 if pi3["status"] == "succeeded" else 1
    except StripeError as e:
        print("Stripe refused:", e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
