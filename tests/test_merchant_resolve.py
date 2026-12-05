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
from leash.stripe_rail.fake_history import HistoryFakeStripe
from leash.stripe_rail.rail import StripeRail


@pytest.fixture
def rail():
    fake = HistoryFakeStripe()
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


# ---- directory merchants: verified at Stripe, with history ----------------------------------------

def test_directory_merchant_is_verified_at_stripe_and_new_without_history(rail):
    it = resolve.review_merchant(rail, "bottega-rossi")
    acct = rail.merchant_account("bottega-rossi")
    assert it["status"] == "verified" and it["slug"] == "bottega-rossi" and it["name"] == "Bottega Rossi"
    assert it["stripe"]["customer"] == acct.customer and it["stripe"]["iban"] == acct.iban
    assert it["stripe"]["iban"].startswith("IE") and it["stripe"]["dashboard_url"] is None  # sim: no dashboard
    assert it["history"]["tier"] == "NEW" and it["needs_confirmation"] and not it["needs_override"]
    assert it["simulated"] is None


def test_directory_merchant_is_known_after_a_recorded_payment(rail):
    _settle(rail)
    _settle(rail, cents=1250)
    it = resolve.review_merchant(rail, "bottega-rossi")
    h = it["history"]
    assert h["tier"] == "KNOWN" and h["payments"] == 2 and h["total"] == "36.50"
    assert h["ibans"] == [it["stripe"]["iban"]]
    assert not it["needs_confirmation"] and not it["needs_override"]
    assert it["reason"] == h["line"]


def test_changed_when_stripe_now_gives_a_different_iban(rail):
    # The user paid Bottega Rossi at an IBAN that is not the one Stripe gives today.
    _settle(rail, iban="IE589229731635085951174")
    it = resolve.review_merchant(rail, "bottega-rossi")
    assert it["history"]["tier"] == "CHANGED" and it["needs_override"] and not it["needs_confirmation"]
    assert it["reason"].startswith("Bottega Rossi's IBAN changed since your last payment (IE..1174 -> IE..")
    assert it["reason"].endswith("This is how invoice fraud starts.")


def test_changed_demo_simulation_is_labelled(rail):
    _settle(rail)
    real = rail.merchant_account("bottega-rossi").iban
    it = resolve.review_merchant(rail, "bottega-rossi", simulate_changed=True)
    assert it["stripe"]["iban"] == resolve.SIMULATED_IBAN and history.dots(resolve.SIMULATED_IBAN) == "IE..9999"
    assert it["history"]["tier"] == "CHANGED" and it["needs_override"]
    assert it["reason"] == (f"Bottega Rossi's IBAN changed since your last payment ({history.dots(real)} -> IE..9999). "
                            "This is how invoice fraud starts.")
    assert it["simulated"] == "iban_changed" and it["simulation_note"].startswith("Demo simulation:")
    # The rail itself is untouched: approval would still bind what Stripe really gives.
    assert rail.merchant_account("bottega-rossi").iban == real


def test_resolution_uses_the_rails_account_so_approval_binds_what_was_reviewed(rail):
    it = resolve.review_merchant(rail, "torrefazione-brera")
    n = len(rail.fake.customers)
    acct = rail.merchant_account("torrefazione-brera")
    assert (acct.customer, acct.iban) == (it["stripe"]["customer"], it["stripe"]["iban"])
    assert len(rail.fake.customers) == n  # cached: no second customer, no second lookup


def test_stripe_down_means_cannot_approve():
    def down(request):
        raise httpx.ConnectError("down")
    r = StripeRail(StripeClient("sk_test_sim", transport=httpx.MockTransport(down), live=False), "sim")
    it = resolve.review_merchant(r, "bottega-rossi")
    assert it["status"] == "error" and "Leash will not guess a payee" in it["reason"]
    assert resolve.blockers([it]) == [it["reason"]]


# ---- names the directory does not know: Stripe candidates, never the web ---------------------------

def test_unknown_name_with_a_typo_gets_stripe_candidates(rail):
    for s in ("bottega-rossi", "torrefazione-brera"):
        rail.merchant_account(s)  # the user's merchants at Stripe
    it = resolve.review_phrase(rail, "Bottega Rosi")
    assert it["status"] == "candidates" and it["slug"] is None
    assert [c["slug"] for c in it["candidates"]] == ["bottega-rossi"]
    assert it["candidates"][0]["in_directory"] and it["candidates"][0]["name"] == "Bottega Rossi"
    assert it["reason"] == '"Bottega Rosi" is not a merchant Leash knows. At Stripe you pay Bottega Rossi: did you mean that?'
    assert ("GET", "/v1/customers/search") in rail.fake.calls


def test_unknown_name_without_a_match_cannot_be_approved(rail):
    rail.merchant_account("bottega-rossi")
    it = resolve.review_phrase(rail, "Cartoleria Bianchi")
    assert it["status"] == "not_found" and it["candidates"] == []
    assert "never looks merchants up on the web" in it["reason"]
    assert resolve.blockers([it]) == [it["reason"]]


def test_candidates_are_only_this_users_merchants(rail):
    rail.client.create_customer(name="Leash smoke · Bottega Rossi", email="leash-smoke+bottega-rossi@example.com",
                                metadata={"leash_merchant": "bottega-rossi", "leash_user": "smoke"},
                                idempotency_key="smoke")
    rail.client.create_customer(name="Someone else", email="x@example.com", metadata={}, idempotency_key="x")
    assert resolve.review_phrase(rail, "Bottega Rossi")["status"] == "not_found"
    rail.merchant_account("bottega-rossi")
    cands = resolve.review_phrase(rail, "Bottega Rossi")["candidates"]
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


def test_review_lists_directory_merchants_then_unknown_names(rail):
    items = resolve.review(rail, ["bottega-rossi"], ["Cartoleria Bianchi"], simulate_changed={"bottega-rossi"})
    assert [i["status"] for i in items] == ["verified", "not_found"]
    assert items[0]["simulated"] == "iban_changed"


# ---- the approval rule ----------------------------------------------------------------------------

def test_blockers_new_needs_confirmation_changed_needs_override(rail):
    _settle(rail, "torrefazione-brera")
    _settle(rail, "bottega-rossi", iban="IE589229731635085951174")  # CHANGED
    items = resolve.review(rail, ["torrefazione-brera", "bottega-rossi", "libreria-navigli"])
    assert [i["history"]["tier"] for i in items] == ["KNOWN", "CHANGED", "NEW"]
    b = resolve.blockers(items)
    assert len(b) == 2 and b[0].startswith("HOLD: Bottega Rossi's IBAN changed") and b[1].startswith("Confirm Libreria Navigli first")
    # Confirming a CHANGED merchant is not enough: it needs the override.
    assert len(resolve.blockers(items, confirmed={"libreria-navigli", "bottega-rossi"})) == 1
    assert resolve.blockers(items, confirmed={"libreria-navigli"}, overridden={"bottega-rossi"}) == []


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


def test_a_merchant_the_user_did_not_name_exactly_needs_confirmation_even_when_known(rail):
    _settle(rail)
    it = resolve.review_merchant(rail, "bottega-rossi", said="Bottega Rosi")
    assert it["history"]["tier"] == "KNOWN" and it["matched"] == "inferred" and it["needs_confirmation"]
    assert it["reason"].startswith('You wrote "Bottega Rosi", not Bottega Rossi: confirm it is the shop you mean.')
    assert resolve.blockers([it]) and resolve.blockers([it], confirmed={"bottega-rossi"}) == []
    assert resolve.review_merchant(rail, "bottega-rossi")["matched"] == "named"
