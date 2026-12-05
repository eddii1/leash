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


# ---- "Your history with this shop" ---------------------------------------------------------------------

def _settled_through_the_rail(rail):
    """A payment the way a run makes it: checkout order, bank COMPLETED, settled by StripeRun.after_payment."""
    from leash.models import BankResult, PaymentRequest
    from leash.stripe_rail.rail import StripeRun

    m = server.compiler.build(TASK, {"merchant_slugs": ["bottega-rossi"], "items": ["Lamy Safari fountain pen"]})
    m, _ = rail.bind(m)
    run = StripeRun(rail, m)
    run.checkout("bottega-rossi", "lamy-safari-charcoal", 1, server.Decimal("24.00"), "Lamy Safari fountain pen, charcoal")
    req = PaymentRequest(payee_name="Bottega Rossi", iban=m.payees[0].iban, amount=server.Decimal("24.00"))
    run.after_payment(req, BankResult(ok=True, status="COMPLETED", transaction_id="tx-1"))
    return m


def test_history_lists_the_orders_newest_first_with_where_the_money_went(client, rail):
    _settled_through_the_rail(rail)
    rail.checkout_intent("m-open", "bottega-rossi", "matite-graphite-set", 1, server.Decimal("8.90"), "Matite graphite set")
    body = client.get("/api/history/bottega-rossi").json()
    iban = rail.merchant_account("bottega-rossi").iban
    assert body["merchant"] == {"slug": "bottega-rossi", "name": "Bottega Rossi"}
    assert body["source"] == "Stripe test-mode PaymentIntents for this customer" and body["stripe_mode"] == "sim"
    assert body["tier"] == "KNOWN" and body["total"] == "24.00" and body["paid_count"] == 1
    assert body["summary"].startswith("You have paid Bottega Rossi once, on ")
    open_, paid = body["payments"]  # newest first
    assert open_["status"] == "open" and open_["amount"] == "8.90" and open_["order_ref"]
    assert paid == {
        "date": paid["date"], "amount": "24.00", "currency": "EUR", "iban": history.dots(iban), "iban_full": iban,
        "status": "succeeded", "stripe_status": "succeeded", "product": "Lamy Safari fountain pen, charcoal × 1",
        "order_ref": paid["order_ref"], "payment_intent": paid["payment_intent"], "mandate": paid["mandate"],
        "dashboard_url": None, "via": "Stripe bank transfer"}
    assert paid["order_ref"] and len(paid["order_ref"]) == 12  # stamped at settlement: paid orders keep it
    assert body["ibans_seen"] == [{"iban": history.dots(iban), "iban_full": iban, "first": paid["date"],
                                   "last": open_["date"], "count": 2, "paid": 1}]
    assert body["simulated"] is None and body["current_iban"]["iban_full"] == iban


def test_verify_links_to_the_same_history(client, rail):
    _settled_through_the_rail(rail)
    mid = _draft(client)["mandate"]["id"]
    (it,) = client.post(f"/api/mandate/{mid}/verify").json()["merchants"]
    h = it["your_history"]
    assert h["history_url"] == "/api/history/bottega-rossi"
    listed = client.get(h["history_url"]).json()
    assert (listed["tier"], listed["summary"], listed["total"]) == (h["tier"], h["summary"], h["total"])
    (it,) = client.post(f"/api/mandate/{mid}/verify", params={"simulate": "iban_changed"}).json()["merchants"]
    assert it["your_history"]["history_url"] == "/api/history/bottega-rossi?simulate=iban_changed"
    sim = client.get(it["your_history"]["history_url"]).json()
    assert sim["tier"] == "CHANGED" == it["your_history"]["tier"] and sim["hold_reason"] == it["hold_reason"]
    assert sim["current_iban"]["iban"] == "IE..9999" and sim["simulated"]["kind"] == "iban_changed"
    assert sim["simulated"]["real_iban"] == rail.merchant_account("bottega-rossi").iban
    assert sim["payments"][0]["iban_full"] == sim["simulated"]["real_iban"]  # the payments stay real


def test_history_of_a_shop_never_paid_creates_nothing_at_stripe(client, rail):
    n = len(rail.fake.customers)
    body = client.get("/api/history/libreria-navigli").json()
    assert body["tier"] == "NEW" and body["payments"] == [] and body["ibans_seen"] == [] and body["customer"] is None
    assert body["summary"] == "First time paying Libreria Navigli." and len(rail.fake.customers) == n


def test_history_errors_and_secrets(client, monkeypatch):
    assert client.get("/api/history/nope").status_code == 404
    assert client.get("/api/history/bottega-rossi", params={"simulate": "x"}).status_code == 422
    assert "sk_test" not in client.get("/api/history/bottega-rossi").text
    monkeypatch.setattr(server, "STRIPE", None)
    assert client.get("/api/history/bottega-rossi").status_code == 409


def test_history_caps_the_list_at_50(client, rail):
    for i in range(53):
        rail.checkout_intent(f"m-{i}", "bottega-rossi", "lamy-safari-charcoal", 1, server.Decimal("1.00"))
    body = client.get("/api/history/bottega-rossi").json()
    assert len(body["payments"]) == 50 and body["truncated"] is True
    assert body["payments"][0]["date"] >= body["payments"][-1]["date"]
    assert body["ibans_seen"][0]["count"] == 53


# ---- the Stripe calls behind verify, history and lookup (`stripe_calls`) ------------------------------

CALL_KEYS = {"step", "method", "path", "params", "status", "ms", "response", "dashboard_url", "mode"}


def test_verify_shows_the_stripe_calls_in_the_order_they_happened(client, rail):
    acct = _paid(rail)
    mid = _draft(client)["mandate"]["id"]
    body = client.post(f"/api/mandate/{mid}/verify").json()
    (it,) = body["merchants"]
    made = it["stripe_calls"]
    assert body["stripe_calls"] == made and all(set(c) == CALL_KEYS for c in made)
    steps = list(dict.fromkeys(c["step"] for c in made))
    assert steps == ["Find Bottega Rossi among your Stripe merchants", "Read your past payments to it",
                     "Ask Stripe for its bank account (IBAN)", "Read the merchant record"]
    find, past = made[0], made[1]
    assert (find["method"], find["path"], find["status"], find["mode"]) == ("GET", "/v1/customers", 200, "sim")
    assert find["params"] == {"email": rail.customer_email("bottega-rossi"), "limit": "10"}
    assert find["response"]["count"] == 1 and find["response"]["data"][0] == {
        "id": acct.customer, "object": "customer", "name": "Bottega Rossi · Leash demo",
        "email": rail.customer_email("bottega-rossi")}
    assert past["path"] == "/v1/payment_intents" and past["params"]["customer"] == acct.customer
    assert past["response"]["count"] == 1 and past["response"]["data"][0]["metadata"]["leash_payee_iban"] == acct.iban
    fi = next(c for c in made if c["path"].endswith("/funding_instructions"))
    assert fi["method"] == "POST" and fi["params"]["bank_transfer[eu_bank_transfer][country]"] == "IE"
    assert fi["response"]["bank_transfer"]["financial_addresses"][0]["iban"]["iban"] == acct.iban
    rec = made[-1]
    assert rec["path"] == "/v1/payment_intents/search" and "metadata['merchant']" in rec["params"]["query"]
    assert all(isinstance(c["ms"], int) and c["dashboard_url"] is None for c in made)  # sim: no dashboard
    # What approval keeps on the mandate is the decision, not the screen's request list.
    assert "stripe_calls" not in body["mandate"]["verification"]["merchants"][0]
    assert "sk_test" not in str(body) and "Bearer" not in str(body)


def test_history_and_lookup_show_their_stripe_calls(client, rail):
    acct = _paid(rail)
    made = client.get("/api/history/bottega-rossi").json()["stripe_calls"]
    assert [c["step"] for c in made][:2] == ["Find Bottega Rossi among your Stripe merchants",
                                            "Read your past payments to it"]
    assert made[1]["params"]["customer"] == acct.customer and made[1]["response"]["count"] == 1
    item = client.get("/api/merchants/lookup", params={"name": "Bottega Rosi"}).json()
    assert item["stripe_calls"] and {c["step"] for c in item["stripe_calls"]} == {
        'Search your Stripe merchants for "Bottega Rosi"'}
    assert item["stripe_calls"][0]["path"].startswith("/v1/customers")


def test_stripe_calls_trim_errors_and_never_carry_the_key():
    from leash.stripe_rail import calls

    with calls.recording("live") as made, calls.step("Ask Stripe for its bank account (IBAN)"):
        calls.record("POST", "/v1/customers/cus_1/funding_instructions", [("currency", "eur")], 400,
                     {"error": {"type": "invalid_request_error", "message": "bad sk_test_abc123", "code": "x"}},
                     sent_at=0.0, dashboard=lambda o: f"https://d/{o}", secrets=("sk_test_abc123",))
    calls.record("GET", "/v1/customers", [], 200, {}, sent_at=0.0, dashboard=lambda o: None)  # closed: dropped
    (c,) = made
    assert c["response"] == {"error": {"type": "invalid_request_error", "code": "x", "message": "bad [redacted]"}}
    assert c["step"] == "Ask Stripe for its bank account (IBAN)" and c["mode"] == "live" and c["dashboard_url"] is None
