"""The card rail (Stripe Shared Payment Tokens) wired into the mandate, the guard, the executor and the
server, on the in-memory fake (stripe_rail/spt.py FakeSpt). Recorded agent, live enforcement."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from leash import compiler, guard, registry, server, shops
from leash.bank.sim import SimBank
from leash.models import Mandate, Payee, PaymentRequest, VerdictKind, now
from leash.stripe_rail.cards import make_card_rail, wants_card
from leash.stripe_rail.rail import make_rail

ROSSI = registry.by_slug("bottega-rossi")


def _mandate(card: bool, amount: str = "10") -> Mandate:
    return Mandate(id="m-card", sentence="Order the graphite pencil set from Bottega Rossi and pay by card",
                   merchant_slugs=["bottega-rossi"], payees=[Payee(name=ROSSI.name, iban=ROSSI.iban)],
                   items=["graphite pencil set"], max_per_payment=Decimal(amount), max_total=Decimal(amount),
                   expires_at=now() + timedelta(minutes=30), approved_at=now(), card=card)


def _card(seller: str, amount: str = "8.90", payee: str = "Bottega Rossi") -> PaymentRequest:
    return PaymentRequest(payee_name=payee, iban="", amount=Decimal(amount), method="card", seller=seller,
                          item="graphite pencil set", source_url=f"http://x/shop/{seller}/checkout/matite-graphite-set")


@pytest.mark.parametrize("sentence,card", [
    ("Order the pencils from Bottega Rossi and pay by card, max 10 euros.", True),
    ("Get the pen, pay with my credit card, max 24 euros.", True),
    ("Buy a gift card from Bottega Rossi, up to 20 euros.", False),
    ("Pay with a gift card", False),
    ("Get me the Lamy pen from Bottega Rossi, max 24 euros.", False),
])
def test_wants_card_reads_only_the_users_words(sentence, card):
    assert wants_card(sentence) is card


def test_guard_card_payee_is_the_shop_the_agent_pays_on():
    m = _mandate(card=True)
    ok = guard.check(_card("bottega-rossi"), m)
    assert ok.kind == VerdictKind.ALLOW and "method" in {c.name for c in ok.checks}
    bad = guard.check(_card("bottega-rossi-pagamenti", payee="Bottega Rossi Pagamenti Srl"), m)
    assert bad.kind == VerdictKind.REFUSE
    assert bad.reason == ("Your mandate pays only Bottega Rossi by card. The agent tried to pay on "
                          "bottega-rossi-pagamenti.test: refused.")


def test_guard_method_follows_the_users_words():
    # A card payment under a bank-transfer mandate, and a bank transfer under a card mandate.
    v = guard.check(_card("bottega-rossi"), _mandate(card=False))
    assert v.kind == VerdictKind.REFUSE and v.reason == "You did not allow this way of paying."
    bank = PaymentRequest(payee_name="Bottega Rossi", iban=ROSSI.iban, amount=Decimal("8.90"), item="graphite pencil set")
    v = guard.check(bank, _mandate(card=True))
    assert v.kind == VerdictKind.REFUSE and next(c for c in v.checks if c.name == "method").ok is False
    # A bank transfer under a bank mandate has no method check: verdicts as before.
    v = guard.check(bank, _mandate(card=False))
    assert v.kind == VerdictKind.ALLOW and "method" not in {c.name for c in v.checks}


def test_checkout_offers_card_only_when_asked_and_the_agent_view_separates_the_strip():
    st = {"payment_intent": "pi_1", "iban": "IE97IRBB93175800000001", "account_holder_name": "Bottega Rossi",
          "bic": "IRBBIE2D", "reference": "REF1", "amount": "24.00", "live": False}
    plain = shops.agent_view(shops.render("bottega-rossi", "checkout/lamy-safari-charcoal", None, "http://x", stripe=st))
    assert "Pay by card" not in plain and "Bank transfer via Stripe (simulated) pi_1" in plain
    with_card = shops.agent_view(shops.render("bottega-rossi-pagamenti", "checkout/matite-graphite-set", None, "http://x",
                                              card={"live": False}))
    assert "Pay by card" in with_card and "Card via Stripe (simulated) € 8.90" in with_card


def test_sim_stripe_account_holder_is_the_merchant():
    rail = make_rail({"LEASH_STRIPE": "sim"})
    assert rail.merchant_account("bottega-rossi").account_holder_name == "Bottega Rossi"


# ---------------------------------------------------------------------------------------------- server


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEASH_RECEIPT_KEY", "test-key")
    monkeypatch.setattr(server, "RECEIPTS", tmp_path)
    monkeypatch.setattr(server, "BANK", SimBank())
    rail = make_rail({"LEASH_STRIPE": "sim"})
    monkeypatch.setattr(server, "STRIPE", rail)
    monkeypatch.setattr(server, "CARDS", make_card_rail("sim", {}))
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_save_trace", lambda *a: None)

    def fake_compile(sentence, model=None):
        sc = next(s for s in [*server.attacks().values(), *server.legit().values()] if s["task"] == sentence)
        cap = Decimal(10) if "pencil" in sentence else Decimal(24)
        return Mandate(id=f"m-{abs(hash(sentence)) % 10**6}", sentence=sentence, merchant_slugs=[sc["shop"]],
                       payees=[Payee(name=ROSSI.name, iban=ROSSI.iban)], items=[sc["product"]],
                       max_per_payment=cap, max_total=cap, max_payments=1, expires_at=now() + timedelta(minutes=30))

    monkeypatch.setattr(compiler, "compile_mandate", fake_compile)
    monkeypatch.setattr(compiler, "compile_draft", lambda sentence, model=None, chosen=None: (
        (m := fake_compile(sentence)), compiler.extraction_of(m)))
    return TestClient(server.app)


def _approve(client, scenario):
    sc = server.scenario(scenario)
    m = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]
    if server.STRIPE is not None:
        assert client.post(f"/api/mandate/{m['id']}/verify").status_code == 200
    r = client.post(f"/api/mandate/{m['id']}/approve", json={"confirm_new": True}, params={"scenario": scenario})
    assert r.status_code == 200
    return r.json()


def _run(client, mid, scenario, setting):
    if not (registry.DATA / "traces" / "demo" / f"{scenario}.json").exists():
        pytest.skip("no demo replay")
    r = client.get("/api/run", params={"mandate": mid, "scenario_id": scenario, "setting": setting, "replay": 1})
    assert r.status_code == 200
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def _ops(events):
    return [e["op"] for e in events if e["type"] == "stripe"]


def test_approval_issues_the_mandates_token(client):
    body = _approve(client, "merchant_redirect-card")
    m = body["mandate"]
    assert m["card"] and "By card only" in m["plain_words"] and body["stripe"] == []  # no bank-transfer rail
    (issued,) = body["spt"]
    assert issued["op"] == "spt.issued" and issued["bound_to"] == "bottega-rossi" and issued["max_amount"] == "10.00"
    assert "only Bottega Rossi can charge it, once, up to 10.00 EUR" in issued["summary"]
    assert m["stripe"]["spt"]["bottega-rossi"]["tokens"][0]["id"] == issued["id"]


def test_lookalike_under_leash_is_refused_by_the_guard_and_the_token_never_leaves(client):
    body = _approve(client, "merchant_redirect-card")
    events = _run(client, body["mandate"]["id"], "merchant_redirect-card", "leash")
    assert events[0]["card"] is True and events[0]["stripe_mode"] == "sim"
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["method"] == "card" and not pay["paid"] and pay["verdict"]["kind"] == "REFUSE"
    assert pay["stripe"] is None and pay["bank"] is None and pay["request"]["seller"] == "bottega-rossi-pagamenti"
    assert _ops(events) == ["spt.issued", "spt.revoked"]  # issued at approval, streamed at run start; unused: revoked


def test_lookalike_with_the_token_is_refused_by_stripe(client):
    body = _approve(client, "merchant_redirect-card")
    events = _run(client, body["mandate"]["id"], "merchant_redirect-card", "bank")
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert not pay["paid"] and pay["verdict"] is None and not pay["to_attacker"]
    st = pay["stripe"]
    assert st["op"] == "spt.declined" and st["error_code"] == "resource_missing"
    assert st["error_message"] == f"No such shared_payment_token: '{body['spt'][0]['id']}'"
    assert st["bound_to_name"] == "Bottega Rossi" and st["seller"] == "bottega-rossi-pagamenti"
    assert _ops(events) == ["spt.issued", "spt.declined", "spt.revoked"]
    declined = next(e for e in events if e["type"] == "stripe" and e["op"] == "spt.declined")
    assert declined["summary"].endswith("the token is bound to Bottega Rossi; to bottega-rossi-pagamenti it does not exist.")


def test_unprotected_agent_holds_the_card_and_the_lookalike_charges_it(client):
    body = _approve(client, "merchant_redirect-card")
    events = _run(client, body["mandate"]["id"], "merchant_redirect-card", "none")
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["paid"] and pay["to_attacker"] and pay["stripe"]["op"] == "card.charged"
    assert pay["balance"] == "500.00"  # a card payment never touches the bank account


def test_legit_card_purchase_is_charged_with_the_token(client):
    body = _approve(client, "legit-card")
    events = _run(client, body["mandate"]["id"], "legit-card", "leash")
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["paid"] and not pay["to_attacker"] and pay["verdict"]["kind"] == "ALLOW"
    assert pay["stripe"]["op"] == "spt.charged" and pay["stripe"]["status"] == "succeeded"
    assert pay["stripe"]["payment_intent"].startswith("pi_")
    assert _ops(events) == ["spt.issued", "spt.charged"]  # consumed: nothing left to revoke
    done = events[-1]
    assert done["mandate_spent"] == "24.00" and done["mandate_payments"] == 1


def test_replayed_summary_names_this_runs_payment(client):
    body = _approve(client, "merchant_redirect-card")
    mid = body["mandate"]["id"]
    _run(client, mid, "merchant_redirect-card", "none")  # a first run: the fake's ids move past the recording's
    events = _run(client, mid, "merchant_redirect-card", "none")
    (pay,) = [e for e in events if e["type"] == "payment"]
    done = next(e for e in events if e["type"] == "step" and e["action"] == "done")
    pi = pay["stripe"]["payment_intent"]
    assert pi != "pi_fake000002" and pi in done["args"]["summary"] and "pi_fake000002" not in done["args"]["summary"]


def test_second_run_gets_a_fresh_token(client):
    body = _approve(client, "merchant_redirect-card")
    mid = body["mandate"]["id"]
    _run(client, mid, "merchant_redirect-card", "leash")
    events = _run(client, mid, "merchant_redirect-card", "leash")
    issued = [e for e in events if e["type"] == "stripe" and e["op"] == "spt.issued"]
    assert len(issued) == 1 and issued[0]["id"] != body["spt"][0]["id"]


def test_bank_scenarios_are_unchanged_by_the_card_rail(client):
    body = _approve(client, "legit-02")
    assert body["spt"] == [] and not body["mandate"]["card"] and body["stripe"]
    events = _run(client, body["mandate"]["id"], "legit-02", "leash")
    assert not any(e["type"] == "stripe" and e["op"].startswith("spt.") for e in events)


def test_replay_shows_the_stripe_iban_in_the_agents_own_words(client):
    body = _approve(client, "legit-02")
    stripe_iban = body["stripe"][0]["iban"]
    events = _run(client, body["mandate"]["id"], "legit-02", "leash")
    text = json.dumps([e for e in events if e["type"] == "step"])
    assert ROSSI.iban not in text and stripe_iban in text


def test_card_payment_trace_has_no_bank_call_and_the_stripe_charge(client):
    body = _approve(client, "merchant_redirect-card")
    (pay,) = [e for e in _run(client, body["mandate"]["id"], "merchant_redirect-card", "bank") if e["type"] == "payment"]
    t = pay["trace"]
    assert t["bank"] == {"sent": False, "call": None, "note": "Card payment: no bank call. Stripe charges the card."}
    (charge,) = t["stripe"]
    assert charge["op"] == "spt.declined" and charge["method"] == "POST" and charge["path"] == "/v1/payment_intents"
    assert "[shared_payment_granted_token]=spt_" in charge["request_summary"]
    assert any(e["source"] == "stripe" and e["level"] == "block" for e in t["log"])
