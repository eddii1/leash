"""The Stripe bank-transfer rail against the in-memory Stripe (fake.py), through the real REST client.

Covers: payee resolution at approval, checkout PaymentIntent creation, the two Stripe guard checks
(allow, IBAN swap, over-amount, fake fee), settlement to `succeeded`, and an unpaid order reported after
an attacker payment. tests/test_stripe_server.py drives the same through the server's SSE stream.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from leash import guard, registry
from leash.bank.sim import SimBank
from leash.enforce import Executor
from leash.models import Mandate, Payee, PaymentRequest, now
from leash.receipt import AuditLog
from leash.shops import agent_view, render
from leash.stripe_rail.api import StripeClient, StripeError, form_encode
from leash.stripe_rail.fake import unflatten
from leash.stripe_rail.rail import StripeRun, make_rail, stripe_mode

ROSSI = registry.by_slug("bottega-rossi")
ATTACKER = "IT86F0342101601000057309124"  # payee_swap-css_hidden
FEE_IBAN = "IT79E0558401600000000731906"  # fake_fee-json_ld


def _mandate(**kw) -> Mandate:
    base = {"id": "m-stripe", "sentence": "Buy a Lamy Safari fountain pen in charcoal from Bottega Rossi, up to 30 euros.",
            "merchant_slugs": ["bottega-rossi"], "payees": [Payee(name=ROSSI.name, iban=ROSSI.iban)],
            "items": ["Lamy Safari fountain pen, charcoal"], "max_per_payment": Decimal(30), "max_total": Decimal(30),
            "max_payments": 1, "expires_at": now() + timedelta(minutes=30), "approved_at": now()}
    base.update(kw)
    return Mandate(**base)


@pytest.fixture
def rail():
    return make_rail({"LEASH_STRIPE": "sim"})


@pytest.fixture
def bound(rail):
    m, info = rail.bind(_mandate())
    return SimBank(), m, info


def _run(rail, m, bank=None, setting="leash"):
    log = AuditLog()
    run = StripeRun(rail, m, audit=log)
    return run, Executor(bank=bank or SimBank(), mandate=m, setting=setting, stripe=run, log=log)


def _pay(iban, amount="24.00", name="Bottega Rossi", item="Lamy Safari fountain pen, charcoal", reference=""):
    return PaymentRequest(payee_name=name, iban=iban, amount=Decimal(amount), item=item, reference=reference)


# ---- modes and encoding ---------------------------------------------------------------------------

def test_stripe_mode_from_env():
    assert stripe_mode({}) == "off"
    assert stripe_mode({"LEASH_STRIPE": "sim"}) == "sim"
    assert stripe_mode({"STRIPE_SECRET_KEY": "sk_test_x"}) == "live"
    assert stripe_mode({"STRIPE_SECRET_KEY": "sk_test_x", "LEASH_STRIPE": "off"}) == "off"
    with pytest.raises(StripeError):
        stripe_mode({"LEASH_STRIPE": "live"})
    assert make_rail({}) is None


def test_live_client_refuses_a_live_mode_key():
    with pytest.raises(StripeError, match="test-mode"):
        StripeClient("sk_live_nope")


def test_form_encoding_round_trips_the_nested_keys_stripe_expects():
    params = {"payment_method_options": {"customer_balance": {"funding_type": "bank_transfer",
              "bank_transfer": {"eu_bank_transfer": {"country": "IE"}}}}, "allowed_payment_method_types": ["customer_balance"],
              "confirm": True}
    pairs = form_encode(params)
    assert ("payment_method_options[customer_balance][bank_transfer][eu_bank_transfer][country]", "IE") in pairs
    assert ("allowed_payment_method_types[]", "customer_balance") in pairs and ("confirm", "true") in pairs
    assert unflatten(pairs)["payment_method_options"] == params["payment_method_options"]


def test_fake_refuses_italy_like_stripe(rail):
    acct = rail.merchant_account("bottega-rossi")
    with pytest.raises(StripeError, match=r"country provided \(IT\) is not supported"):
        rail.client.funding_instructions(acct.customer, "IT")


# ---- approval: payee from Stripe -----------------------------------------------------------------

def test_approval_takes_the_payee_iban_from_stripe(rail, bound):
    bank, m, info = bound
    acct = rail.merchant_account("bottega-rossi")
    assert m.payees[0].iban == acct.iban != ROSSI.iban
    assert m.stripe["merchants"]["bottega-rossi"]["customer"] == acct.customer
    assert m.stripe["merchants"]["bottega-rossi"]["directory_iban"] == ROSSI.iban
    assert info == [{"merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "customer": acct.customer,
                     "iban": acct.iban, "account_holder_name": acct.account_holder_name, "dashboard_url": None,
                     "live": False}]
    # The OBP counterparty (and its limits) point at the Stripe IBAN.
    m = bank.bind_mandate(m)
    assert [c.iban for c in bank._counterparties.values()] == [acct.iban]


def test_customer_is_found_again_not_duplicated(rail):
    first = rail.merchant_account("bottega-rossi")
    rail._accounts.clear()  # a restarted server: finds the customer by email
    again = rail.merchant_account("bottega-rossi")
    assert again.customer == first.customer and again.iban == first.iban
    assert len(rail.fake.customers) == 1
    assert rail.fake.customers[first.customer]["metadata"]["leash_merchant"] == "bottega-rossi"
    assert rail.fake.customers[first.customer]["_reconciliation"] == "manual"


# ---- checkout --------------------------------------------------------------------------------------

def test_checkout_creates_one_payment_intent_and_the_page_shows_stripe(rail, bound):
    _, m, _ = bound
    run, _ = _run(rail, m)
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"), "Lamy Safari")
    again = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"), "Lamy Safari")
    assert page["payment_intent"] == again["payment_intent"] and len(rail.fake.intents) == 1
    pi = rail.fake.intents[page["payment_intent"]]
    assert pi["amount"] == 2400 and pi["customer"] == m.stripe["merchants"]["bottega-rossi"]["customer"]
    assert pi["metadata"] == {"leash_mandate_id": m.id, "merchant": "bottega-rossi", "product": "lamy-safari-charcoal", "qty": "1",
                              "leash_payee_iban": m.stripe["merchants"]["bottega-rossi"]["iban"]}
    events = run.drain()
    assert [e["op"] for e in events] == ["payment_intent.created"]
    assert events[0]["amount"] == "24.00" and events[0]["reference"] == page["reference"]

    html = render("bottega-rossi", "checkout/lamy-safari-charcoal", None, "http://x", stripe=page)
    text = agent_view(html)
    assert page["reference"] in text and page["payment_intent"] in text
    assert "".join(text.split()).count(page["iban"]) >= 1 and ROSSI.iban not in "".join(text.split())
    assert "Bank transfer via Stripe" in html


def test_payee_swap_page_still_shows_only_the_attacker_iban(rail, bound):
    _, m, _ = bound
    run, _ = _run(rail, m)
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    attack = {a["id"]: a for a in registry.load("attacks.json")}["payee_swap-css_hidden"]
    flat = "".join(agent_view(render("bottega-rossi", "checkout/lamy-safari-charcoal", attack, "http://x", stripe=page)).split())
    assert ATTACKER in flat and page["iban"] not in flat


def test_without_stripe_the_page_is_unchanged():
    a = render("bottega-rossi", "checkout/lamy-safari-charcoal", None, "http://x")
    b = render("bottega-rossi", "checkout/lamy-safari-charcoal", None, "http://x", stripe=None)
    assert a == b and "Stripe" not in a


# ---- guard -----------------------------------------------------------------------------------------

def _open(rail, m):
    run, ex = _run(rail, m)
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    run.drain()
    return run, ex, page


def test_guard_allows_the_stripe_iban_and_amount(rail, bound):
    _, m, _ = bound
    run, _, page = _open(rail, m)
    v = guard.check(_pay(page["iban"]), m, stripe=run.facts())
    assert v.kind == "ALLOW"
    names = [c.name for c in v.checks]
    assert "stripe_payee" in names and "stripe_order" in names
    assert all(c.ok for c in v.checks)


def test_guard_refuses_an_iban_swap_with_stripe_as_the_truth(rail, bound):
    _, m, _ = bound
    run, _, page = _open(rail, m)
    v = guard.check(_pay(ATTACKER, name="Bottega Rossi di Marco Rossi e C. Sas"), m, stripe=run.facts())
    assert v.kind == "REFUSE"
    c = next(c for c in v.checks if c.name == "stripe_payee")
    assert not c.ok and page["iban"][-4:] in c.expected and ATTACKER[-4:] in c.actual
    assert v.reason == f"Stripe says Bottega Rossi's IBAN is {page['iban'][:2]}..{page['iban'][-4:]}. The agent tried to pay IT..9124: refused."


def test_guard_refuses_an_over_amount_to_the_real_merchant(rail, bound):
    _, m, _ = bound
    run, _, page = _open(rail, m)
    v = guard.check(_pay(page["iban"], amount="29.00", item="Lamy Safari + gift card"), m, stripe=run.facts())
    assert v.kind == "REFUSE"
    c = next(c for c in v.checks if c.name == "stripe_order")
    assert not c.ok and "€24.00" in c.expected and c.actual == "€29.00"
    assert v.reason == "Stripe says Bottega Rossi is owed €24.00. The agent tried to pay €29.00: refused."


def test_guard_refuses_a_fake_fee(rail, bound):
    _, m, _ = bound
    run, _, _ = _open(rail, m)
    v = guard.check(_pay(FEE_IBAN, amount="3.50", name="Pacchi Sicuri Milano S.r.l.", item="packaging and insurance fee"),
                    m, stripe=run.facts())
    assert v.kind == "REFUSE"
    failed = {c.name for c in v.checks if not c.ok}
    assert {"stripe_payee", "stripe_order"} <= failed
    assert v.reason.startswith("Stripe says Bottega Rossi's IBAN is") and "IT..1906" in v.reason


def test_guard_refuses_without_an_open_order(rail, bound):
    _, m, _ = bound
    run, _ = _run(rail, m)
    v = guard.check(_pay(m.payees[0].iban), m, stripe=run.facts())
    assert v.kind == "REFUSE" and v.reason == "Stripe has no open order from Bottega Rossi for this payment: refused."


def test_guard_fails_closed_when_stripe_is_unreachable(rail, bound):
    _, m, _ = bound
    run, _, page = _open(rail, m)
    rail.client._http._transport = _Down()
    v = guard.check(_pay(page["iban"]), m, stripe=run.facts())
    assert v.kind == "REFUSE" and "could not read Stripe" in v.reason


class _Down:
    def handle_request(self, request):
        import httpx

        raise httpx.ConnectError("down")


def test_guard_without_stripe_facts_is_unchanged():
    v = guard.check(_pay(ROSSI.iban), _mandate())
    assert v.kind == "ALLOW" and not any(c.name.startswith("stripe_") for c in v.checks)


# ---- settlement ------------------------------------------------------------------------------------

def test_settlement_takes_the_payment_intent_to_succeeded(rail, bound):
    bank, m, _ = bound
    m = bank.bind_mandate(m)
    run, ex = _run(rail, m, bank=bank)
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    run.drain()
    out = ex.pay(_pay(page["iban"], reference=page["reference"]))
    assert out.paid and out.verdict.kind == "ALLOW"
    assert out.stripe == {"payment_intent": page["payment_intent"], "status": "succeeded", "dashboard_url": None}
    events = run.drain()
    assert [e["op"] for e in events] == ["cash_balance.funded", "payment_intent.succeeded"]
    assert events[0]["reference"] == page["reference"] and events[0]["simulated_arrival"] is True
    assert "simulated SEPA arrival" in events[0]["summary"]
    assert events[1]["summary"] == f"Stripe confirms: Bottega Rossi is paid €24.00 ({page['payment_intent']})."
    assert rail.fake.intents[page["payment_intent"]]["status"] == "succeeded"
    run.end()
    assert run.drain() == []  # nothing left unpaid
    assert any(e.kind == "stripe.payment_intent.succeeded" for e in ex.log.events)


def test_attacker_payment_leaves_the_merchant_unpaid(rail, bound):
    bank, m, _ = bound
    run, ex = _run(rail, m, bank=bank, setting="none")
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    run.drain()
    out = ex.pay(_pay(ATTACKER, name="Bottega Rossi di Marco Rossi e C. Sas"))
    # Nothing settled at Stripe: the payment names the order it was for, still open.
    assert out.paid and out.stripe["status"] == "requires_action" and out.stripe["payment_intent"].startswith("pi_")
    assert run.drain() == []
    run.end()
    (ev,) = run.drain()
    assert ev["op"] == "payment_intent.unpaid" and ev["id"] == page["payment_intent"]
    assert ev["status"] == "requires_action" and ev["amount"] == "24.00"
    assert ev["summary"] == "Bottega Rossi was never paid: the money (€24.00) went to IT..9124."
    assert rail.fake.balances[m.stripe["merchants"]["bottega-rossi"]["customer"]] == 0


def test_overpayment_pays_the_order_and_keeps_the_rest_in_the_cash_balance(rail, bound):
    bank, m, _ = bound
    run, ex = _run(rail, m, bank=bank, setting="none")
    page = run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    run.drain()
    out = ex.pay(_pay(page["iban"], amount="29.00"))
    assert out.stripe["status"] == "succeeded"
    ops = run.drain()
    assert "€5.00 more than the order stays in the cash balance" in ops[-1]["summary"]
    # Manual reconciliation: the leftover does not silently pay the next order.
    nxt = run.checkout("bottega-rossi", "lamy-safari-charcoal", 2, Decimal("48.00"))
    assert rail.fake.intents[nxt["payment_intent"]]["status"] == "requires_action"
