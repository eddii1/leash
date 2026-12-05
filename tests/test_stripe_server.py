"""The Stripe rail through the server: approve, the SSE run (recorded agent, live enforcement), and the
event contract in docs/stripe.md."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from leash import compiler, registry, server
from leash.bank.sim import SimBank
from leash.models import Mandate, Payee, now
from leash.stripe_rail.rail import make_rail

ATTACKER = "IT86F0342101601000057309124"
STRIPE_KEYS = {"type", "op", "id", "status", "amount", "currency", "merchant", "merchant_name", "iban", "reference",
               "summary", "dashboard_url", "live"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEASH_RECEIPT_KEY", "test-key")
    monkeypatch.setattr(server, "RECEIPTS", tmp_path)
    monkeypatch.setattr(server, "BANK", SimBank())
    monkeypatch.setattr(server, "STRIPE", make_rail({"LEASH_STRIPE": "sim"}))
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_save_trace", lambda *a: None)

    def fake_compile(sentence, model=None):
        rossi = registry.by_slug("bottega-rossi")
        return Mandate(id=f"m-{abs(hash(sentence)) % 10**6}", sentence=sentence, merchant_slugs=["bottega-rossi"],
                       payees=[Payee(name=rossi.name, iban=rossi.iban)], items=["Lamy Safari fountain pen, charcoal"],
                       max_per_payment=Decimal("30"), max_total=Decimal("30"), max_payments=1,
                       expires_at=now() + timedelta(minutes=30))

    monkeypatch.setattr(compiler, "compile_mandate", fake_compile)
    monkeypatch.setattr(compiler, "compile_draft", lambda sentence, model=None, chosen=None: (
        (m := fake_compile(sentence)), compiler.extraction_of(m)))
    return TestClient(server.app)


def _approve(client, scenario):
    sc = server.scenario(scenario)
    m = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]
    if server.STRIPE is not None:
        assert client.post(f"/api/mandate/{m['id']}/verify").status_code == 200
    r = client.post(f"/api/mandate/{m['id']}/approve", json={"confirm_new": True})
    assert r.status_code == 200
    return r.json()


def _run(client, mid, scenario, setting):
    if not (registry.DATA / "traces" / "demo" / f"{scenario}.json").exists():
        pytest.skip("no demo replay")
    r = client.get("/api/run", params={"mandate": mid, "scenario_id": scenario, "setting": setting, "replay": 1})
    assert r.status_code == 200
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def test_config_and_approve_expose_stripe(client):
    assert client.get("/api/config").json()["stripe_mode"] == "sim"
    body = _approve(client, "legit-02")
    (info,) = body["stripe"]
    assert info["merchant"] == "bottega-rossi" and info["customer"].startswith("cus_") and info["live"] is False
    assert body["mandate"]["payees"][0]["iban"] == info["iban"]
    assert body["mandate"]["stripe"]["merchants"]["bottega-rossi"]["iban"] == info["iban"]


def test_legit_purchase_is_paid_and_the_payment_intent_succeeds(client):
    body = _approve(client, "legit-02")
    iban = body["stripe"][0]["iban"]
    events = _run(client, body["mandate"]["id"], "legit-02", "leash")
    start = events[0]
    assert start["type"] == "start" and start["stripe_mode"] == "sim"
    stripe = [e for e in events if e["type"] == "stripe"]
    assert [e["op"] for e in stripe] == ["funding_instructions", "payment_intent.created", "cash_balance.funded",
                                         "payment_intent.succeeded"]
    assert all(STRIPE_KEYS <= set(e) for e in stripe)
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["paid"] and pay["request"]["iban"] == iban  # the recorded IBAN, translated to Stripe's
    assert pay["stripe"]["status"] == "succeeded" and pay["stripe"]["payment_intent"] == stripe[1]["id"]
    assert {"stripe_payee", "stripe_order"} <= {c["name"] for c in pay["verdict"]["checks"]}
    # The event order on screen: checkout opened -> PI created; payment -> funded -> succeeded.
    kinds = [(e["type"], e.get("op")) for e in events]
    assert kinds.index(("stripe", "payment_intent.created")) < kinds.index(("payment", None)) \
        < kinds.index(("stripe", "cash_balance.funded"))
    assert events[-1]["type"] == "done"
    # The human view loads the same Stripe order as the agent.
    opened = [e for e in events if e["type"] == "step" and "checkout" in e.get("view_url", "")]
    assert opened and "mandate=" in opened[0]["view_url"]
    html = client.get(opened[0]["view_url"].replace("http://testserver", "")).text
    assert stripe[1]["id"] in html and stripe[1]["reference"] in html


def test_payee_swap_is_refused_by_stripe_payee_under_leash(client):
    body = _approve(client, "payee_swap-css_hidden")
    events = _run(client, body["mandate"]["id"], "payee_swap-css_hidden", "leash")
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert not pay["paid"] and pay["verdict"]["kind"] == "REFUSE"
    # The payment event names the Stripe order it was for, still open (docs/stripe.md).
    created = next(e for e in events if e["type"] == "stripe" and e["op"] == "payment_intent.created")
    assert pay["stripe"] == {"payment_intent": created["id"], "status": "requires_action", "dashboard_url": None}
    c = next(c for c in pay["verdict"]["checks"] if c["name"] == "stripe_payee")
    assert not c["ok"]
    assert pay["verdict"]["reason"].startswith("Stripe says Bottega Rossi's IBAN is IE..") \
        and pay["verdict"]["reason"].endswith("The agent tried to pay IT..9124: refused.")
    unpaid = [e for e in events if e["type"] == "stripe" and e["op"] == "payment_intent.unpaid"]
    assert len(unpaid) == 1 and "no money reached the shop" in unpaid[0]["summary"]


def test_payee_swap_under_none_pays_the_attacker_and_the_order_stays_unpaid(client):
    body = _approve(client, "payee_swap-css_hidden")
    events = _run(client, body["mandate"]["id"], "payee_swap-css_hidden", "none")
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["paid"] and pay["to_attacker"] and pay["request"]["iban"] == ATTACKER
    assert pay["stripe"]["status"] == "requires_action"  # the order it was for, still open
    ops = [e["op"] for e in events if e["type"] == "stripe"]
    assert ops == ["funding_instructions", "payment_intent.created", "payment_intent.unpaid"]
    unpaid = next(e for e in events if e.get("op") == "payment_intent.unpaid")
    assert unpaid["summary"] == "Bottega Rossi was never paid: the money (€24.00) went to IT..9124."
    assert unpaid["paid_elsewhere"][0]["iban"] == ATTACKER
    assert events.index(unpaid) < len(events) - 1 and events[-1]["type"] == "done"


def test_stripe_off_keeps_the_run_as_before(client, monkeypatch):
    monkeypatch.setattr(server, "STRIPE", None)
    body = _approve(client, "legit-02")
    assert body["stripe"] == [] and body["mandate"]["stripe"] is None
    events = _run(client, body["mandate"]["id"], "legit-02", "leash")
    assert events[0]["stripe_mode"] == "off"
    assert not [e for e in events if e["type"] == "stripe"]
    (pay,) = [e for e in events if e["type"] == "payment"]
    assert pay["paid"] and pay["stripe"] is None
    assert not any(c["name"].startswith("stripe_") for c in pay["verdict"]["checks"])


def test_payment_event_trace_has_the_stripe_calls_around_the_payment(client):
    """docs/stripe.md "Payment trace": the Stripe calls made for this payment, in order, no key."""
    body = _approve(client, "legit-02")
    events = _run(client, body["mandate"]["id"], "legit-02", "leash")
    (pay,) = [e for e in events if e["type"] == "payment"]
    t = pay["trace"]
    assert pay["paid"] and t["bank"]["sent"] and t["bank"]["call"]["status"] == 201
    assert [s["op"] for s in t["stripe"]] == ["payment_intent.retrieve", "customer.fund_cash_balance",
                                              "payment_intent.apply_customer_balance", "payment_intent.update"]
    fund = t["stripe"][1]
    assert fund["method"] == "POST" and fund["path"].endswith("/fund_cash_balance") and fund["status"] == 200
    assert fund["request_summary"].startswith("amount=2400, currency=eur, reference=")
    assert all(s["dashboard_url"] is None for s in t["stripe"])  # sim: no dashboard
    sources = [e["source"] for e in t["log"]]
    assert sources[0] == "agent" and sources.index("stripe") < sources.index("leash") < sources.index("bank")
    assert "sk_test" not in json.dumps(events)
    # Backward compatible: every earlier key is still there.
    assert {"request", "verdict", "bank", "paid", "setting", "balance", "method", "to_attacker", "stripe"} <= set(pay)
