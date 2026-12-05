"""The three steps before a run, through the server (docs/stripe.md, "Merchant verification"):
POST /api/mandate (extraction, no Stripe), POST /api/mandate/{id}/verify (your history, Stripe, merchant
record; KNOWN / NEW / CHANGED), POST /api/mandate/{id}/approve (confirm_new, override_changed, bank binding).
The compiler runs for real on its deterministic path (no model); Stripe is the in-memory fake."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from leash import llm, server
from leash.bank.sim import SimBank
from leash.stripe_rail import history, resolve
from leash.stripe_rail.rail import make_rail

TASK = "Get me the charcoal Lamy Safari fountain pen from Bottega Rossi, max 24 euros."


@pytest.fixture
def rail():
    return make_rail({"LEASH_STRIPE": "sim"})


@pytest.fixture
def client(monkeypatch, tmp_path, rail):
    monkeypatch.setenv("LEASH_RECEIPT_KEY", "test-key")
    monkeypatch.delenv("LEASH_DEMO_CHANGED_IBAN", raising=False)
    monkeypatch.setattr(server, "RECEIPTS", tmp_path)
    monkeypatch.setattr(server, "BANK", SimBank())
    monkeypatch.setattr(server, "STRIPE", rail)

    def no_model(*a, **k):
        raise llm.LLMError("no model in tests")
    monkeypatch.setattr(llm, "complete_json", no_model)
    return TestClient(server.app)


def _paid(rail, slug="bottega-rossi", iban=None):
    """A past payment the way Leash makes it: a checkout order (IBAN recorded), funded and applied."""
    intent, _ = rail.checkout_intent("m-past", slug, "lamy-safari-charcoal", 1, server.Decimal("24.00"))
    acct = rail.merchant_account(slug)
    if iban:
        rail.fake.set_payee_iban(intent.id, iban)
    rail.client.fund_cash_balance(acct.customer, 2400, intent.reference)
    rail.client.apply_customer_balance(intent.id, 2400)
    return acct


def _draft(client, sentence=TASK, **extra):
    r = client.post("/api/mandate", json={"sentence": sentence, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _events(mid):
    return [(e.kind, e.data) for e in server.LOGS[mid].events]


# ---- step 1: extraction only --------------------------------------------------------------------------

def test_compile_returns_the_draft_and_how_each_value_was_read_without_calling_stripe(client, rail):
    body = _draft(client)
    m, ex = body["mandate"], body["extraction"]
    assert m["approved_at"] is None and m["verification"] is None
    assert ex["merchants"] == [{"slug": "bottega-rossi", "name": "Bottega Rossi", "named_as": "Bottega Rossi",
                                "matched": "named"}]
    assert (ex["price_cap"], ex["per_payment"], ex["payments"], ex["expires_in_minutes"]) == ("24.00", "24.00", 1, 30)
    assert ex["expires_at"] == m["expires_at"] and ex["method"] == "bank_transfer" and ex["unknown_merchants"] == []
    how = ex["how"]
    assert how["amount"] == "your words: 'max 24 euros' (no model reachable: your words alone)"
    assert how["merchant"] == "your words: 'Bottega Rossi'"
    assert how["payments"] == "1: you did not ask for more (default)"
    assert how["expiry"] == "30 minutes: you did not say (default)"
    assert rail.fake.calls == []  # no Stripe in step 1
    assert _events(m["id"])[0][0] == "mandate.compiled"


def test_compile_reads_counts_and_durations_from_the_words(client):
    ex = _draft(client, "Buy three Lamy cartridges from Bottega Rossi, 5 euros each, three payments, within 2 hours")["extraction"]
    assert (ex["per_payment"], ex["price_cap"], ex["payments"], ex["expires_in_minutes"]) == ("5.00", "15.00", 3, 120)
    assert ex["how"]["payments"] == "your words: 'three payments'" and ex["how"]["expiry"] == "your words: '2 hours'"


def test_an_unknown_shop_is_refused_with_the_name_to_look_up(client):
    r = client.post("/api/mandate", json={"sentence": "Buy a notebook from Cartoleria Bianchi, up to 20 euros."})
    assert r.status_code == 422
    assert r.json()["unknown_merchants"] == ["Cartoleria Bianchi"] and "GET /api/merchants/lookup" in r.json()["detail"]


def test_lookup_offers_the_users_stripe_merchants_and_the_pick_compiles(client, rail):
    rail.merchant_account("bottega-rossi")
    item = client.get("/api/merchants/lookup", params={"name": "Bottega Rosi"}).json()
    assert [c["slug"] for c in item["candidates"]] == ["bottega-rossi"]
    assert client.get("/api/merchants/lookup", params={"name": "Cartoleria Bianchi"}).json()["candidates"] == []
    ex = _draft(client, "Get me the charcoal Lamy Safari fountain pen from Bottega Rosi, max 24 euros.",
                merchants=["bottega-rossi"])["extraction"]
    assert ex["merchants"] == [{"slug": "bottega-rossi", "name": "Bottega Rossi", "named_as": "Bottega Rosi",
                                "matched": "chosen"}]
    assert ex["how"]["merchant"] == "you picked Bottega Rossi at Stripe for 'Bottega Rosi'"


# ---- step 2: verify ------------------------------------------------------------------------------------

def test_verify_new_merchant_needs_confirmation_and_sets_the_stripe_payee(client, rail):
    mid = _draft(client)["mandate"]["id"]
    body = client.post(f"/api/mandate/{mid}/verify").json()
    (it,) = body["merchants"]
    acct = rail.merchant_account("bottega-rossi")
    assert body["can_approve"] is True and it["needs_confirmation"] and it["hold_reason"] is None
    assert it["your_history"]["tier"] == "NEW" and it["your_history"]["summary"] == "First time paying Bottega Rossi."
    assert it["stripe"]["iban"] == acct.iban and it["stripe"]["customer"] == acct.customer
    assert it["merchant_record"]["label"] == "Merchant record at Stripe (demo account)"
    m = body["mandate"]
    assert m["payees"][0]["iban"] == acct.iban and m["stripe"]["merchants"]["bottega-rossi"]["iban"] == acct.iban
    assert m["verification"]["merchants"][0]["slug"] == "bottega-rossi" and m["approved_at"] is None
    kind, data = _events(mid)[-1]
    assert kind == "mandate.verified" and data["merchants"][0]["tier"] == "NEW"


def test_verify_known_merchant_approves_plainly(client, rail):
    acct = _paid(rail)
    mid = _draft(client)["mandate"]["id"]
    (it,) = client.post(f"/api/mandate/{mid}/verify").json()["merchants"]
    h = it["your_history"]
    assert h["tier"] == "KNOWN" and h["payments"] == 1 and h["last_iban"] == acct.iban and not it["needs_confirmation"]
    assert h["summary"].startswith("You have paid Bottega Rossi once, on ")
    r = client.post(f"/api/mandate/{mid}/approve")
    assert r.status_code == 200 and r.json()["merchants"][0]["decision"] == "approved"


def test_verify_changed_holds_until_an_explicit_override(client, rail):
    _paid(rail, iban="IE589229731635085951174")  # the user's last payment went to another IBAN
    mid = _draft(client)["mandate"]["id"]
    body = client.post(f"/api/mandate/{mid}/verify").json()
    (it,) = body["merchants"]
    assert body["can_approve"] is False and it["your_history"]["tier"] == "CHANGED"
    assert it["hold_reason"].startswith("Bottega Rossi's IBAN changed since your last payment (IE..1174 -> ")
    for flags in ({}, {"confirm_new": True}):
        r = client.post(f"/api/mandate/{mid}/approve", json=flags)
        assert r.status_code == 409 and "HOLD" in r.json()["detail"]
    assert _events(mid)[-1][0] == "mandate.approval_refused"
    r = client.post(f"/api/mandate/{mid}/approve", json={"override_changed": True})
    assert r.status_code == 200
    (d,) = r.json()["merchants"]
    assert d["decision"] == "override" and d["tier"] == "CHANGED" and d["simulated"] is False
    kind, data = _events(mid)[-1]
    assert kind == "mandate.approved" and data["override_changed"] is True and data["merchants"][0]["decision"] == "override"


@pytest.mark.parametrize("how", ["query", "env"])
def test_simulated_change_is_labelled_and_binds_the_real_iban(client, rail, monkeypatch, how):
    acct = _paid(rail)
    mid = _draft(client)["mandate"]["id"]
    if how == "env":
        monkeypatch.setenv("LEASH_DEMO_CHANGED_IBAN", "bottega-rossi")
        body = client.post(f"/api/mandate/{mid}/verify").json()
    else:
        body = client.post(f"/api/mandate/{mid}/verify", params={"simulate": "iban_changed"}).json()
    (it,) = body["merchants"]
    assert it["your_history"]["tier"] == "CHANGED" and body["can_approve"] is False
    assert it["stripe"]["iban"] == resolve.SIMULATED_IBAN and it["simulated"]["real_iban"] == acct.iban
    assert f"({history.dots(acct.iban)} -> IE..9999)" in it["hold_reason"]
    assert body["mandate"]["payees"][0]["iban"] == acct.iban  # the payee is what Stripe really gives
    r = client.post(f"/api/mandate/{mid}/approve", json={"override_changed": True}).json()
    assert r["merchants"][0]["simulated"] is True and r["bank"]["counterparties"][0]["iban"] == acct.iban


def test_verify_rejects_an_unknown_simulation_and_runs_again_until_approval(client):
    mid = _draft(client)["mandate"]["id"]
    assert client.post(f"/api/mandate/{mid}/verify", params={"simulate": "nope"}).status_code == 422
    assert client.post(f"/api/mandate/{mid}/verify").status_code == 200
    assert client.post(f"/api/mandate/{mid}/verify").status_code == 200
    assert client.post(f"/api/mandate/{mid}/approve", json={"confirm_new": True}).status_code == 200
    assert client.post(f"/api/mandate/{mid}/verify").status_code == 409


def test_a_shop_the_sentence_names_but_stripe_does_not_know_blocks_approval(client):
    body = _draft(client, "Buy the Lamy ink from Bottega Rossi and a notebook from Cartoleria Bianchi, up to 20 euros.")
    assert body["extraction"]["unknown_merchants"] == ["Cartoleria Bianchi"]
    mid = body["mandate"]["id"]
    v = client.post(f"/api/mandate/{mid}/verify").json()
    assert [i["slug"] for i in v["merchants"]] == ["bottega-rossi", None] and v["can_approve"] is False
    r = client.post(f"/api/mandate/{mid}/approve", json={"confirm_new": True, "override_changed": True})
    assert r.status_code == 409 and "never looks merchants up on the web" in r.json()["detail"]


# ---- step 3: approve -----------------------------------------------------------------------------------

def test_approve_needs_verify_first_when_stripe_is_on(client):
    mid = _draft(client)["mandate"]["id"]
    r = client.post(f"/api/mandate/{mid}/approve")
    assert r.status_code == 409 and "Verify the merchant at Stripe first" in r.json()["detail"]


def test_approve_new_needs_confirm_new_then_binds_at_the_bank(client, rail):
    mid = _draft(client)["mandate"]["id"]
    client.post(f"/api/mandate/{mid}/verify")
    r = client.post(f"/api/mandate/{mid}/approve")
    assert r.status_code == 409 and r.json()["detail"] == "New merchant for you: confirm Bottega Rossi once. (confirm_new)"
    body = client.post(f"/api/mandate/{mid}/approve", json={"confirm_new": True}).json()
    iban = rail.merchant_account("bottega-rossi").iban
    (cp,) = body["bank"]["counterparties"]
    assert cp["name"] == "Bottega Rossi" and cp["iban"] == iban and cp["counterparty_id"]
    assert body["bank"]["limits"] == {"per_payment": "24.00", "total": "24.00", "payments": 1,
                                      "source": "your words", "enforced_by": "your bank (OBP)"}
    assert body["bank"]["view"] == "_leash_agent" and body["bank"]["mode"] == "sim"
    assert (cp["name_source"], cp["iban_source"]) == ("your words", "Stripe")
    rules = {r["rule"]: r for r in body["bank"]["rules"]}
    assert rules["Payee name"]["source"] == "your words" and rules["Payee IBAN"] == {
        "rule": "Payee IBAN", "value": iban, "source": "Stripe"}
    assert rules["Max per payment"]["source"] == rules["Max in total"]["source"] == "your words"
    assert rules["Number of payments"]["source"] == rules["Valid until"]["source"] == "Leash default"
    assert rules["Enforced by"]["source"] == "your bank (OBP)"


def test_approve_shows_the_obp_calls_that_bound_the_mandate_without_secrets(client, rail, monkeypatch):
    monkeypatch.setenv("OBP_OWNER_PASSWORD", "pw-should-never-show")
    mid = _draft(client)["mandate"]["id"]
    client.post(f"/api/mandate/{mid}/verify")
    body = client.post(f"/api/mandate/{mid}/approve", json={"confirm_new": True}).json()
    iban = rail.merchant_account("bottega-rossi").iban
    cp, lim, view = body["bank"]["obp"]
    assert cp["step"] == "Create the payee (counterparty): Bottega Rossi" and cp["mode"] == "sim"
    assert cp["method"] == "POST" and cp["path"].endswith("/owner/counterparties") and cp["status"] == 201
    assert cp["request"]["other_account_routing_address"] == iban == cp["response"]["other_account_routing_address"]
    assert cp["response"]["counterparty_id"] == body["bank"]["counterparties"][0]["counterparty_id"]
    assert lim["step"] == "Set the limits: Bottega Rossi, on view _leash_agent"
    assert lim["request"]["max_single_amount"] == "24.00" and lim["request"]["max_number_of_transactions"] == 1
    assert lim["path"].endswith(f"/views/_leash_agent/counterparties/{cp['response']['counterparty_id']}/limits")
    assert view["step"] == "The agent's restricted access (view)" and view["source"] == "as created by obp_setup.py"
    text = str(body)
    assert "pw-should-never-show" not in text and "DirectLogin" not in text and "consumer_key" not in text
    assert body["stripe"][0]["iban"] == iban and body["merchants"][0]["decision"] == "confirmed"
    assert body["mandate"]["approved_at"]


def test_with_stripe_off_nothing_changes(client, monkeypatch):
    monkeypatch.setattr(server, "STRIPE", None)
    mid = _draft(client)["mandate"]["id"]
    assert client.post(f"/api/mandate/{mid}/verify").json()["merchants"] == []
    body = client.post(f"/api/mandate/{mid}/approve").json()
    assert body["stripe"] == [] and body["merchants"] == [] and body["bank"]["counterparties"][0]["counterparty_id"]


def test_config_lists_the_labelled_simulation_scenario(client):
    legit = {t["id"]: t for t in client.get("/api/config").json()["legit"]}
    assert legit["trust-iban_changed"]["simulate"] == "iban_changed" and "simulate" not in legit["legit-02"]
