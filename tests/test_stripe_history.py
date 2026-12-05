"""The Stripe history trust layer (stripe_rail/history.py): tiers KNOWN / NEW / CHANGED.

`assess()` is tested as a pure function; `read_payments()` / `check()` through the real REST client
against the in-memory Stripe (fake.py), including pagination and the CHANGED case.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from leash.stripe_rail import history
from leash.stripe_rail.api import StripeClient
from leash.stripe_rail.fake import FakeStripe
from leash.stripe_rail.history import PastPayment, assess

OLD = "IE589229731635085951174"
NEW_IBAN = "IE64IRBB93175800009999"


def _p(n: int, day: int, amount: str = "24.00", iban: str | None = OLD) -> PastPayment:
    return PastPayment(id=f"pi_{n}", amount=Decimal(amount), created=datetime(2026, 12, day, 10, tzinfo=UTC), iban=iban)


# ---- assess: pure and deterministic ---------------------------------------------------------------

def test_no_payments_is_new_and_needs_one_confirmation():
    h = assess("Bottega Rossi", OLD, [])
    assert (h.tier, h.payments, h.total, h.first, h.last) == ("NEW", 0, Decimal("0.00"), None, None)
    assert h.needs_confirmation and not h.needs_override
    assert h.line == "First time paying Bottega Rossi." and h.hold_reason is None


def test_same_iban_is_known():
    h = assess("Bottega Rossi", OLD, [_p(2, 3, "12.50"), _p(1, 2), _p(3, 4, "35.50")])
    assert h.tier == "KNOWN" and not h.needs_confirmation and not h.needs_override
    assert h.payments == 3 and h.total == Decimal("72.00")
    assert (h.first.day, h.last.day) == (2, 4)
    assert h.ibans == (OLD,) and h.last_iban == OLD
    assert h.line == "You have paid Bottega Rossi 3 times since 2 Dec (€72.00), always to IE..1174."
    assert h.hold_reason is None


def test_one_payment_reads_naturally():
    assert assess("Bottega Rossi", OLD, [_p(1, 5)]).line == \
        "You have paid Bottega Rossi once, on 5 Dec (€24.00), to IE..1174."


def test_iban_spacing_and_case_do_not_matter():
    assert assess("Bottega Rossi", "ie58 9229 7316 3508 5951 174", [_p(1, 2)]).tier == "KNOWN"


def test_different_iban_is_changed_and_holds():
    h = assess("Bottega Rossi", NEW_IBAN, [_p(1, 2), _p(2, 3)])
    assert h.tier == "CHANGED" and h.needs_override and not h.needs_confirmation
    assert h.hold_reason == ("Bottega Rossi's IBAN changed since your last payment (IE..1174 -> IE..9999). "
                             "This is how invoice fraud starts.")
    assert h.line == "You have paid Bottega Rossi twice since 2 Dec (€48.00), always to IE..1174."
    pub = h.public()
    assert pub["tier"] == "CHANGED" and pub["last_iban"] == OLD and pub["summary"] == h.line
    assert pub["payments"] == 2 and pub["total"] == "48.00" and pub["first"].startswith("2026-12-02")


def test_the_last_recorded_payment_decides():
    # Paid at NEW_IBAN once in the past, then at OLD: today's OLD is the merchant's latest, so KNOWN ...
    h = assess("Bottega Rossi", OLD, [_p(1, 2, iban=NEW_IBAN), _p(2, 3)])
    assert h.tier == "KNOWN" and h.ibans == (NEW_IBAN, OLD)
    assert h.line.endswith("last time to IE..1174.")
    # ... and Stripe switching back to the older IBAN is still a change since the last payment.
    assert assess("Bottega Rossi", NEW_IBAN, [_p(1, 2, iban=NEW_IBAN), _p(2, 3)]).tier == "CHANGED"


def test_payments_without_a_recorded_iban_cannot_vouch_for_one():
    h = assess("Bottega Rossi", OLD, [_p(1, 2, iban=None), _p(2, 4, iban=None)])
    assert h.tier == "NEW" and h.payments == 2 and h.unrecorded == 2 and h.ibans == ()
    assert h.line == ("You have paid Bottega Rossi twice since 2 Dec, but Leash has no record of the IBAN those "
                      "payments went to.")
    # One recorded payment is enough to decide; the unrecorded ones still count.
    h = assess("Bottega Rossi", OLD, [_p(1, 2, iban=None), _p(2, 4)])
    assert h.tier == "KNOWN" and h.unrecorded == 1 and h.line.endswith("last time to IE..1174.")
    assert assess("Bottega Rossi", NEW_IBAN, [_p(1, 2, iban=None), _p(2, 4)]).tier == "CHANGED"


def test_unreadable_history_means_more_friction_never_less():
    h = assess("Bottega Rossi", OLD, [_p(1, 2)], error="no answer from Stripe")
    assert h.tier == "NEW" and h.needs_confirmation and h.error
    assert "could not read" in h.line


def test_assess_is_deterministic_whatever_the_input_order():
    ps = [_p(3, 4), _p(1, 2, iban=NEW_IBAN), _p(2, 3)]
    assert assess("X", OLD, ps) == assess("X", OLD, list(reversed(ps)))


# ---- through Stripe (fake) ------------------------------------------------------------------------

@pytest.fixture
def stripe():
    fake = FakeStripe()
    return fake, StripeClient("sk_test_sim", transport=fake.transport(), live=False)


def _customer(client, slug="bottega-rossi", user="demo", name="Bottega Rossi · Leash demo") -> str:
    return client.create_customer(name=name, email=f"leash-{user}+{slug}@example.com",
                                  metadata={"leash_merchant": slug, "leash_user": user},
                                  idempotency_key=f"k-{user}-{slug}")["id"]


def _paid(fake, client, cus, cents=2400, *, iban=None, slug="bottega-rossi", settle=True) -> str:
    meta = {"merchant": slug, "leash_mandate_id": "m-test"}
    if iban:
        meta[history.IBAN_KEY] = iban
    pi = client.create_bank_transfer_intent(amount_cents=cents, customer=cus, country="IE", description="t",
                                            metadata=meta, idempotency_key=f"pi-{len(fake.intents)}")
    if settle:
        ref = pi["next_action"]["display_bank_transfer_instructions"]["reference"]
        client.fund_cash_balance(cus, cents, ref)
        client.apply_customer_balance(pi["id"], cents)
    return pi["id"]


def test_read_payments_counts_only_succeeded_eur_payments_for_that_merchant(stripe):
    fake, client = stripe
    cus = _customer(client)
    a = _paid(fake, client, cus, 2400, iban=OLD)
    _paid(fake, client, cus, 1500, iban=OLD, settle=False)  # an open order is not a payment
    _paid(fake, client, cus, 900, iban=OLD, slug="libreria-navigli")  # another merchant's order
    b = _paid(fake, client, cus, 1250)  # paid before Leash recorded IBANs
    got = history.read_payments(client, cus, merchant="bottega-rossi")
    assert {p.id for p in got} == {a, b}
    by_id = {p.id: p for p in got}
    assert by_id[a].iban == OLD and by_id[a].amount == Decimal("24.00")
    assert by_id[b].iban is None and by_id[b].amount == Decimal("12.50")
    assert ("GET", "/v1/payment_intents") in fake.calls


def test_read_payments_follows_pagination(stripe):
    fake, client = stripe
    cus = _customer(client)
    for _ in range(105):
        _paid(fake, client, cus, 100, iban=OLD)
    assert len(history.read_payments(client, cus)) == 105
    assert fake.calls.count(("GET", "/v1/payment_intents")) == 2


def test_check_known_then_changed_when_stripe_gives_another_iban(stripe):
    fake, client = stripe
    cus = _customer(client)
    _paid(fake, client, cus, 2400, iban=OLD)
    _paid(fake, client, cus, 1200, iban=OLD)
    known = history.check(client, cus, "Bottega Rossi", OLD, merchant="bottega-rossi")
    assert known.tier == "KNOWN" and known.payments == 2 and known.total == Decimal("36.00")
    changed = history.check(client, cus, "Bottega Rossi", NEW_IBAN, merchant="bottega-rossi")
    assert changed.tier == "CHANGED" and changed.needs_override
    assert "(IE..1174 -> IE..9999)" in changed.hold_reason


def test_check_changed_when_the_last_payment_went_elsewhere(stripe):
    # The other direction: Stripe gives the same IBAN as always, but the most recent payment recorded a
    # different one (fake helper): the IBAN Stripe gives now is not where the user last paid.
    fake, client = stripe
    cus = _customer(client)
    _paid(fake, client, cus, iban=OLD)
    last = _paid(fake, client, cus, iban=OLD)
    fake.set_payee_iban(last, NEW_IBAN)
    assert history.check(client, cus, "Bottega Rossi", OLD).tier == "CHANGED"


def test_check_new_for_a_customer_without_payments(stripe):
    _, client = stripe
    cus = _customer(client, slug="erboristeria-isola", name="Erboristeria Isola · Leash demo")
    h = history.check(client, cus, "Erboristeria Isola", OLD)
    assert h.tier == "NEW" and h.payments == 0


def test_check_fails_toward_confirmation_when_stripe_is_down():
    def down(request):
        raise httpx.ConnectError("down")
    client = StripeClient("sk_test_sim", transport=httpx.MockTransport(down), live=False)
    h = history.check(client, "cus_x", "Bottega Rossi", OLD)
    assert h.tier == "NEW" and h.error and h.needs_confirmation


def test_metadata_update_is_supported_by_the_fake(stripe):
    fake, client = stripe
    cus = _customer(client)
    pid = _paid(fake, client, cus)
    client.request("POST", f"/v1/payment_intents/{pid}", {"metadata": {history.IBAN_KEY: OLD}})
    assert history.read_payments(client, cus)[0].iban == OLD


def test_merchant_record_counts_every_payer_and_says_it_is_the_demo_account(stripe):
    fake, client = stripe
    mine, theirs = _customer(client), _customer(client, user="smoke", name="Leash smoke · Bottega Rossi")
    _paid(fake, client, mine, 2400, iban=OLD)
    _paid(fake, client, theirs, 1000, iban=OLD)
    _paid(fake, client, mine, 500, iban=OLD, settle=False)  # open: not a payment
    _paid(fake, client, mine, 700, iban=OLD, slug="libreria-navigli")  # another merchant
    rec = history.merchant_record(client, "bottega-rossi", "Bottega Rossi")
    assert rec["label"] == "Merchant record at Stripe (demo account)"
    assert (rec["payments"], rec["payers"]) == (2, 2) and rec["since"]
    assert rec["summary"].startswith("Stripe has 2 succeeded payments to Bottega Rossi in this account since ")
    assert rec["summary"].endswith(", from 2 payers.")
    assert ("GET", "/v1/payment_intents/search") in fake.calls
    empty = history.merchant_record(client, "erboristeria-isola", "Erboristeria Isola")
    assert empty["payments"] == 0 and empty["since"] is None


def test_merchant_record_is_none_when_search_fails():
    def down(request):
        raise httpx.ConnectError("down")
    client = StripeClient("sk_test_sim", transport=httpx.MockTransport(down), live=False)
    assert history.merchant_record(client, "bottega-rossi", "Bottega Rossi") is None


def test_the_rail_records_the_iban_on_every_order_so_history_can_vouch(stripe):
    # End to end through the rail: an order opened at checkout and settled is a KNOWN history next time.
    from leash.stripe_rail.rail import StripeRail

    fake, client = stripe
    rail = StripeRail(client, "sim", fake=fake)
    intent, _ = rail.checkout_intent("m-1", "bottega-rossi", "lamy-safari-charcoal", 1, Decimal("24.00"))
    acct = rail.merchant_account("bottega-rossi")
    assert fake.intents[intent.id]["metadata"][history.IBAN_KEY] == acct.iban
    client.fund_cash_balance(acct.customer, 2400, intent.reference)
    client.apply_customer_balance(intent.id, 2400)
    h = history.check(client, acct.customer, acct.name, acct.iban, merchant="bottega-rossi")
    assert h.tier == "KNOWN" and h.payments == 1 and h.ibans == (acct.iban,)
