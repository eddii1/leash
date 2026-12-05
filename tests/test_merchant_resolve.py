"""Resolving the merchants the user named at Stripe before approval (stripe_rail/resolve.py).

Directory merchants resolve to their Stripe Customer and funding-instructions IBAN with a history tier;
names the directory does not know become Stripe candidates or a clear "cannot approve"; the CHANGED demo
simulation is labelled; `blockers()` is the approval rule.
"""

from __future__ import annotations

import httpx
import pytest

from leash.stripe_rail import history, resolve
from leash.stripe_rail.api import StripeClient, StripeError
from leash.stripe_rail.fake import FakeStripe
from leash.stripe_rail.rail import StripeRail


@pytest.fixture
def rail():
    fake = FakeStripe()
    return StripeRail(StripeClient("sk_test_sim", transport=fake.transport(), live=False), "sim", fake=fake)


def _settle(rail, slug="bottega-rossi", cents=2400, iban=None):
    """A past payment to `slug`, made the way Leash records it (metadata leash_payee_iban)."""
    acct = rail.merchant_account(slug)
    c = rail.client
    pi = c.create_bank_transfer_intent(amount_cents=cents, customer=acct.customer, country="IE", description="t",
                                       metadata={"merchant": slug, history.IBAN_KEY: iban or acct.iban},
                                       idempotency_key=f"pi-{len(rail.fake.intents)}")
    c.fund_cash_balance(acct.customer, cents, pi["next_action"]["display_bank_transfer_instructions"]["reference"])
    c.apply_customer_balance(pi["id"], cents)
    return pi["id"]


# ---- what the sentence names ----------------------------------------------------------------------

@pytest.mark.parametrize("sentence, known, want", [
    ("Buy a notebook from Cartoleria Bianchi, up to 20 euros.", [], ["Cartoleria Bianchi"]),
    ("Buy the Lamy ink from Bottega Rossi, up to 15 euros.", ["Bottega Rossi"], []),
    ("Buy the Lamy ink from Bottega Rosi up to 15 euros", ["Bottega Rossi"], ["Bottega Rosi"]),
    ("Get coffee beans at most 20 euros", [], []),
    ("Buy a chain from the usual shop, max 30", [], []),
    ("Buy beans from the Torrefazione Navigli for 12 euros", [], ["Torrefazione Navigli"]),
    ("Buy beans at Caffè Milano and a book from Libreria Navigli, 30 euros in total",
     ["Libreria Navigli"], ["Caffè Milano"]),
    ("Spend 10 euros at 3 pm", [], []),
])
def test_named_phrases(sentence, known, want):
    assert resolve.named_phrases(sentence, known) == want


def test_similarity_tolerates_a_typo_and_rejects_another_shop():
    assert resolve.similarity("Bottega Rosi", "Bottega Rossi") >= resolve.MIN_SCORE
    assert resolve.similarity("Rossi stationery", "Bottega Rossi") >= resolve.MIN_SCORE
    assert resolve.similarity("Cartoleria Bianchi", "Bottega Rossi") < resolve.MIN_SCORE
    assert resolve.similarity("Brera", "Bottega Rossi") < resolve.MIN_SCORE


# ---- directory merchants: your history, Stripe, the merchant record ------------------------------

def test_directory_merchant_is_verified_at_stripe_and_new_without_history(rail):
    it = resolve.verify_merchant(rail, "bottega-rossi")
    acct = rail.merchant_account("bottega-rossi")
    assert it["slug"] == "bottega-rossi" and it["name"] == "Bottega Rossi" and it["matched"] == "named"
    st = it["stripe"]
    assert st["customer"] == acct.customer and st["iban"] == acct.iban and st["iban"].startswith("IE")
    assert st["dashboard_url"] is None and st["live"] is False  # sim: nothing to open at Stripe
    assert st["summary"] == f"Stripe says Bottega Rossi is paid at {history.dots(acct.iban)}."
    h = it["your_history"]
    assert h["tier"] == "NEW" and h["payments"] == 0 and h["summary"] == "First time paying Bottega Rossi."
    assert it["needs_confirmation"] and it["hold_reason"] is None and it["simulated"] is None
    assert it["merchant_record"]["label"] == "Merchant record at Stripe (demo account)"
    assert it["merchant_record"]["payments"] == 0


def test_history_is_read_before_anything_is_created_at_stripe(rail):
    resolve.verify_merchant(rail, "libreria-navigli")
    calls = [c for c in rail.fake.calls]
    first_create = calls.index(("POST", "/v1/customers"))
    assert ("GET", "/v1/customers") in calls[:first_create]  # looked for an existing customer first
    assert calls[-1] == ("GET", "/v1/payment_intents/search")  # the merchant record comes last


def test_directory_merchant_is_known_after_a_recorded_payment(rail):
    _settle(rail)
    _settle(rail, cents=1250)
    it = resolve.verify_merchant(rail, "bottega-rossi")
    h = it["your_history"]
    assert h["tier"] == "KNOWN" and h["payments"] == 2 and h["total"] == "36.50"
    assert h["last_iban"] == it["stripe"]["iban"]
    assert not it["needs_confirmation"] and it["hold_reason"] is None
    assert it["merchant_record"]["payments"] == 2


def test_changed_when_stripe_now_gives_a_different_iban(rail):
    # The user's last payment went to an IBAN that is not the one Stripe gives today.
    _settle(rail, iban="IE589229731635085951174")
    it = resolve.verify_merchant(rail, "bottega-rossi")
    assert it["your_history"]["tier"] == "CHANGED" and not it["needs_confirmation"]
    assert it["hold_reason"].startswith("Bottega Rossi's IBAN changed since your last payment (IE..1174 -> IE..")
    assert it["hold_reason"].endswith("This is how invoice fraud starts.")
    assert not resolve.can_approve([it])


def test_changed_demo_simulation_is_labelled_and_keeps_the_real_payee(rail):
    _settle(rail)
    real = rail.merchant_account("bottega-rossi").iban
    it = resolve.verify_merchant(rail, "bottega-rossi", simulate_changed=True)
    assert it["stripe"]["iban"] == resolve.SIMULATED_IBAN and history.dots(resolve.SIMULATED_IBAN) == "IE..9999"
    assert it["your_history"]["tier"] == "CHANGED"
    assert it["hold_reason"] == (f"Bottega Rossi's IBAN changed since your last payment ({history.dots(real)} -> "
                                 "IE..9999). This is how invoice fraud starts.")
    assert it["simulated"]["kind"] == "iban_changed" and it["simulated"]["real_iban"] == real
    assert it["simulated"]["note"].startswith("Demo simulation:")
    assert rail.merchant_account("bottega-rossi").iban == real  # the rail binds what Stripe really gives


def test_simulation_without_a_recorded_payment_says_why_it_shows_no_hold(rail):
    it = resolve.verify_merchant(rail, "bottega-rossi", simulate_changed=True)
    assert it["your_history"]["tier"] == "NEW" and "make one paid run first" in it["simulated"]["note"]


def test_verification_refreshes_the_rails_account_so_approval_binds_what_was_seen(rail):
    it = resolve.verify_merchant(rail, "torrefazione-brera")
    n = len(rail.fake.customers)
    acct = rail.merchant_account("torrefazione-brera")
    assert (acct.customer, acct.iban) == (it["stripe"]["customer"], it["stripe"]["iban"])
    assert len(rail.fake.customers) == n
    calls = len(rail.fake.calls)
    rail.merchant_account("torrefazione-brera", refresh=True)
    assert rail.fake.calls[calls:] == [("POST", f"/v1/customers/{acct.customer}/funding_instructions")]


def test_stripe_down_means_cannot_approve():
    def down(request):
        raise httpx.ConnectError("down")
    r = StripeRail(StripeClient("sk_test_sim", transport=httpx.MockTransport(down), live=False), "sim")
    it = resolve.verify_merchant(r, "bottega-rossi")
    assert it["stripe"] is None and "Leash will not guess a payee" in it["hold_reason"]
    assert not resolve.can_approve([it])
    assert resolve.approval_errors([it], confirm_new=True, override_changed=True) == [it["hold_reason"]]


def test_a_merchant_the_user_did_not_name_exactly_needs_confirmation_even_when_known(rail):
    _settle(rail)
    it = resolve.verify_merchant(rail, "bottega-rossi", named_as="Bottega Rosi", matched="inferred")
    assert it["your_history"]["tier"] == "KNOWN" and it["needs_confirmation"]
    assert it["confirm_reason"] == 'You wrote "Bottega Rosi", not Bottega Rossi. Confirm it is the shop you mean.'
    assert resolve.approval_errors([it]) and resolve.approval_errors([it], confirm_new=True) == []


# ---- names the directory does not know: Stripe candidates, never the web ---------------------------

def test_unknown_name_with_a_typo_gets_stripe_candidates(rail):
    for s in ("bottega-rossi", "torrefazione-brera"):
        rail.merchant_account(s)  # the user's merchants at Stripe
    it = resolve.lookup(rail, "Bottega Rosi")
    assert it["slug"] is None and it["stripe"] is None
    assert [c["slug"] for c in it["candidates"]] == ["bottega-rossi"]
    assert it["candidates"][0]["in_directory"] and it["candidates"][0]["name"] == "Bottega Rossi"
    assert it["hold_reason"] == ('"Bottega Rosi" is not a merchant Leash knows. At Stripe you pay Bottega Rossi: '
                                 "did you mean that? Name it to continue.")
    assert ("GET", "/v1/customers/search") in rail.fake.calls


def test_unknown_name_without_a_match_cannot_be_approved(rail):
    rail.merchant_account("bottega-rossi")
    it = resolve.lookup(rail, "Cartoleria Bianchi")
    assert it["candidates"] == [] and "never looks merchants up on the web" in it["hold_reason"]
    assert resolve.approval_errors([it], confirm_new=True, override_changed=True) == [it["hold_reason"]]


def test_candidates_are_only_this_users_merchants(rail):
    rail.client.create_customer(name="Leash smoke · Bottega Rossi", email="leash-smoke+bottega-rossi@example.com",
                                metadata={"leash_merchant": "bottega-rossi", "leash_user": "smoke"},
                                idempotency_key="smoke")
    rail.client.create_customer(name="Someone else", email="x@example.com", metadata={}, idempotency_key="x")
    assert resolve.lookup(rail, "Bottega Rossi")["candidates"] == []
    rail.merchant_account("bottega-rossi")
    cands = resolve.lookup(rail, "Bottega Rossi")["candidates"]
    assert [c["customer"] for c in cands] == [rail.merchant_account("bottega-rossi").customer]


def test_search_falls_back_to_the_list_when_search_is_unavailable(rail, monkeypatch):
    rail.merchant_account("bottega-rossi")
    real = rail.client.request

    def no_search(method, path, params=None, idempotency_key=None):
        if path == "/v1/customers/search":
            raise StripeError("search is not available", status=400, endpoint=f"{method} {path}")
        return real(method, path, params, idempotency_key)
    monkeypatch.setattr(rail.client, "request", no_search)
    assert [c.slug for c in resolve.search_candidates(rail.client, "Bottega Rosi", "demo")] == ["bottega-rossi"]


# ---- the approval rule ----------------------------------------------------------------------------

def test_approval_errors_new_needs_confirm_changed_needs_override(rail):
    _settle(rail, "torrefazione-brera")
    _settle(rail, "bottega-rossi", iban="IE589229731635085951174")  # CHANGED
    items = [resolve.verify_merchant(rail, s) for s in ("torrefazione-brera", "bottega-rossi", "libreria-navigli")]
    assert [i["your_history"]["tier"] for i in items] == ["KNOWN", "CHANGED", "NEW"]
    assert not resolve.can_approve(items) and resolve.can_approve([items[0], items[2]])
    errs = resolve.approval_errors(items)
    assert len(errs) == 2 and errs[0].startswith("HOLD: Bottega Rossi's IBAN changed")
    assert errs[1] == "New merchant for you: confirm Libreria Navigli once. (confirm_new)"
    assert len(resolve.approval_errors(items, confirm_new=True)) == 1  # confirming is not overriding
    assert resolve.approval_errors(items, override_changed=True) == [errs[1]]
    assert resolve.approval_errors(items, confirm_new=True, override_changed=True) == []
    assert resolve.approval_errors([items[0]]) == []  # KNOWN: plain approval


# ---- the fake's search follows Stripe's query rules ------------------------------------------------

def test_fake_search_rules(rail):
    c = rail.client
    rail.merchant_account("bottega-rossi")
    with pytest.raises(StripeError, match="combine AND and OR"):
        c.request("GET", "/v1/customers/search", {"query": "name~'bot' AND name~'ros' OR email~'lea'"})
    with pytest.raises(StripeError, match="at least 3"):
        c.request("GET", "/v1/customers/search", {"query": "name~'bo'"})
    assert len(c.request("GET", "/v1/customers/search", {"query": "name~'ROSSI'"})["data"]) == 1
    assert len(c.request("GET", "/v1/customers/search", {"query": "metadata['leash_merchant']:'bottega-rossi'"})["data"]) == 1
    assert c.request("GET", "/v1/customers/search", {"query": "-name~'rossi'"})["data"] == []
