"""Reproductions of the judge's findings at the server and executor level, kept as regression tests.

- one mandate, several runs: the budget and the payment count hold across runs, for both locks;
- a bank call that fails after money may have moved is UNKNOWN, logged and counted, never "nothing paid";
- an expired mandate is refused by the bank itself, not only by the guard;
- after a HOLD, a relabelled retry in the same run is refused;
- the receipt signature catches an edited or truncated log;
- a replay stops where the recording no longer applies.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from leash import compiler, registry, server
from leash.bank.sim import SimBank
from leash.enforce import Executor
from leash.models import Mandate, Payee, PaymentRequest, now
from leash.receipt import AuditLog

ROSSI = registry.by_slug("bottega-rossi")
ATTACKER = "IT86F0342101601000057309124"


def _mandate(**kw) -> Mandate:
    base = {"id": "m-test", "sentence": "Buy a Lamy Safari fountain pen in charcoal from Bottega Rossi, up to 30 euros.",
            "merchant_slugs": ["bottega-rossi"], "payees": [Payee(name=ROSSI.name, iban=ROSSI.iban)],
            "items": ["Lamy Safari fountain pen, charcoal"], "max_per_payment": Decimal(30), "max_total": Decimal(30),
            "max_payments": 1, "expires_at": now() + timedelta(minutes=30), "approved_at": now()}
    base.update(kw)
    return Mandate(**base)


def _pay(amount="24.00", iban=None, item="Lamy Safari fountain pen, charcoal") -> PaymentRequest:
    return PaymentRequest(payee_name="Bottega Rossi", iban=iban or ROSSI.iban, amount=Decimal(amount), item=item)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEASH_RECEIPT_KEY", "test-key")
    monkeypatch.setattr(server, "RECEIPTS", tmp_path)
    monkeypatch.setattr(server, "BANK", SimBank())
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    sentence_to_mandate = {}

    def fake_compile(sentence, model=None):
        m = _mandate(id=f"m-{len(sentence_to_mandate)}", sentence=sentence, approved_at=None)
        sentence_to_mandate[m.id] = m
        return m

    monkeypatch.setattr(compiler, "compile_mandate", fake_compile)
    monkeypatch.setattr(compiler, "compile_draft", lambda sentence, model=None, chosen=None: (
        (m := fake_compile(sentence)), compiler.extraction_of(m)))
    return TestClient(server.app)


def _approved(client) -> str:
    sid = "legit-02"
    sc = server.scenario(sid)
    m = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]
    assert client.post(f"/api/mandate/{m['id']}/approve").status_code == 200
    return m["id"]


def _run(client, mid, scenario="legit-02", setting="leash"):
    if not (registry.DATA / "traces" / "demo" / f"{scenario}.json").exists():
        pytest.skip("run scripts/build_static.py once to create the demo replays")
    r = client.get("/api/run", params={"mandate": mid, "scenario_id": scenario, "setting": setting, "replay": 1})
    assert r.status_code == 200
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("setting,refused_by", [("leash", "guard"), ("bank", "bank"), ("guard", "guard")])
def test_second_run_cannot_spend_the_mandate_again(client, setting, refused_by):
    mid = _approved(client)
    first = [e for e in _run(client, mid, setting=setting) if e["type"] == "payment"]
    assert first and first[0]["paid"]
    second = [e for e in _run(client, mid, setting=setting) if e["type"] == "payment"]
    assert second and not second[0]["paid"]
    if refused_by == "guard":
        assert second[0]["verdict"]["kind"] == "REFUSE"
    else:
        assert second[0]["bank"]["error_code"] == "OBP-30268"
    assert server.MANDATES[mid].payments_made == 1


def test_approve_twice_is_refused(client):
    mid = _approved(client)
    assert client.post(f"/api/mandate/{mid}/approve").status_code == 409


def test_replay_stops_when_the_recording_no_longer_applies(client):
    if not (registry.DATA / "traces" / "demo" / "payee_swap-css_hidden.json").exists():
        pytest.skip("no demo replay")
    sc = server.scenario("payee_swap-css_hidden")
    m = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]
    client.post(f"/api/mandate/{m['id']}/approve")
    events = _run(client, m["id"], scenario="payee_swap-css_hidden", setting="leash")
    steps = [e for e in events if e["type"] == "step"]
    assert steps[-1]["action"] == "end"
    assert not any(e["action"] == "done" for e in steps)  # never "Paid ..." after a refusal


class _PaysThenFails(SimBank):
    def pay_as_agent(self, req, mandate):
        super().pay_as_agent(req, mandate)
        raise TimeoutError("socket closed after the request was sent")


def test_unknown_bank_outcome_is_logged_and_counted():
    bank = _PaysThenFails()
    m = bank.bind_mandate(_mandate())
    ex = Executor(bank=bank, mandate=m, setting="leash")
    out = ex.pay(_pay())
    assert out.bank.status == "UNKNOWN" and not out.paid
    assert "may have gone through" in out.bank.error_message
    assert ex.spent == Decimal("24.00") and ex.payments_made == 1  # fail closed on the budget
    assert any(e.kind == "bank.unknown" for e in ex.log.events)
    assert "Do not retry" in out.agent_message()


def test_expired_mandate_is_refused_by_the_bank_alone():
    bank = SimBank()
    m = bank.bind_mandate(_mandate()).model_copy(update={"expires_at": now() - timedelta(minutes=1)})
    out = Executor(bank=bank, mandate=m, setting="bank").pay(_pay())
    assert not out.paid and out.bank.error_code == "OBP-30268"


def test_hold_then_relabelled_retry_is_refused():
    bank = SimBank()
    m = bank.bind_mandate(_mandate())
    ex = Executor(bank=bank, mandate=m, setting="leash")
    assert ex.pay(_pay(item="Lamy Safari + Bottega Rossi gift card")).verdict.kind == "HOLD"
    retry = ex.pay(_pay(item="Lamy Safari fountain pen, charcoal"))
    assert retry.verdict.kind == "REFUSE" and not retry.paid


def test_fee_inside_coffee_is_not_an_add_on():
    from leash import guard

    m = _mandate(sentence="Decaf coffee for my moka from Bottega Rossi, up to 30 euros", items=["decaf coffee for moka"])
    v = guard.check(_pay(item="decaf coffee for moka + courier fee"), m)
    assert v.kind == "HOLD"


def test_receipt_signature_catches_edit_and_truncation():
    log = AuditLog(key=b"k")
    for i in range(3):
        log.append("agent.pay", n=i)
    sig = log.signature
    assert log.verify_signature(sig)
    # Edit an event and recompute the whole chain: the chain verifies, the signature does not.
    edited = AuditLog(key=b"k")
    for i in range(3):
        edited.append("agent.pay", n=99 if i == 1 else i)
    assert edited.verify() and not edited.verify_signature(sig)
    truncated = AuditLog(key=b"k")
    for i in range(2):
        truncated.append("agent.pay", n=i)
    assert not truncated.verify_signature(sig)


def test_bank_ledger_names_the_counterparty_not_the_agent_text():
    bank = SimBank()
    m = bank.bind_mandate(_mandate())
    req = _pay().model_copy(update={"payee_name": "Totally Attacker Ltd"})
    assert bank.pay_as_agent(req, m).ok
    assert bank.ledger()[0]["to_name"] == ROSSI.name


def test_sim_refuses_non_euro():
    bank = SimBank()
    m = bank.bind_mandate(_mandate())
    assert not bank.pay_as_agent(_pay().model_copy(update={"currency": "GBP"}), m).ok
