"""The payment event's `trace` (src/leash/paytrace.py, docs/stripe.md "Payment trace"): the bank call
exactly as sent and answered, what Leash would have sent when it refused first, the Stripe calls around
the payment, an ordered log, and never a credential."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import httpx
from test_core import SHOP, THIEF, mandate, req
from test_obp import CONFIG, MERCHANT_IBAN, TR_COUNTERPARTY, FakeObp, bound
from test_obp import pay as obp_pay

from leash.bank.obp import AGENT_VIEW_ID, ObpBank
from leash.bank.sim import SIM_ACCOUNT_PATH, SimBank
from leash.enforce import Executor
from leash.models import now
from leash.redact import REDACTED, scrub

TR = f"/obp/v4.0.0{SIM_ACCOUNT_PATH}/{AGENT_VIEW_ID}/transaction-request-types/COUNTERPARTY/transaction-requests"
GUARD_ORDER = ["approved", "expiry", "payee", "currency", "amount", "budget", "count", "product"]


def _run(setting: str, request, cap: str = "15", **kw):
    bank = SimBank()
    m = bank.bind_mandate(mandate(cap=cap, **kw))
    ex = Executor(bank=bank, mandate=m, setting=setting)
    return ex.pay(request), m


def test_allowed_payment_carries_the_bank_call_as_sent_and_the_log_in_order():
    out, m = _run("leash", req())
    t = out.trace
    assert out.paid and t["bank"]["sent"] is True and t["bank"]["mode"] == "sim" and "would_send" not in t["bank"]
    call = t["bank"]["call"]
    assert call["method"] == "POST" and call["path"] == TR and call["status"] == 201
    assert call["request"] == {"to": {"counterparty_id": m.payees[0].counterparty_id},
                               "value": {"currency": "EUR", "amount": "12.50"},
                               "description": "Order 1042", "charge_policy": "SHARED"}
    assert call["response"]["status"] == "COMPLETED" and call["response"]["transaction_ids"] == [out.bank.transaction_id]
    log = t["log"]
    assert log[0]["source"] == "agent" and log[-1]["source"] == "leash"
    checks = [e["data"]["check"] for e in log if e.get("data", {}).get("check")]
    assert checks == GUARD_ORDER  # the guard's own order
    assert next(e["message"] for e in log if e["source"] == "bank").startswith(f"Leash sends POST {TR}")
    assert all(isinstance(e["t"], int) for e in log) and [e["t"] for e in log] == sorted(e["t"] for e in log)
    assert {e["level"] for e in log} == {"info"} and t["stripe"] == []
    assert log[-1]["data"]["paid"] is True and log[-1]["data"]["mandate_spent"] == "12.50"


def test_refused_payment_shows_what_leash_would_have_sent():
    out, _ = _run("leash", req(iban=THIEF))
    b = out.trace["bank"]
    assert not out.paid and out.bank is None
    assert b["sent"] is False and b["call"] is None and b["note"].startswith("Leash refused before the bank")
    ws = b["would_send"]
    assert ws["method"] == "POST" and ws["path"] == f"/obp/v4.0.0{SIM_ACCOUNT_PATH}/{AGENT_VIEW_ID}/counterparties"
    assert ws["request"]["other_account_secondary_routing_address"] == THIEF
    failed = [e for e in out.trace["log"] if e["level"] == "block"]
    assert failed[0]["data"]["check"] == "payee" and any(e["message"].startswith("Leash refuses") for e in failed)


def test_refused_over_cap_would_send_the_counterparty_request():
    out, m = _run("leash", req(amount="20"))
    ws = out.trace["bank"]["would_send"]
    assert ws["path"] == TR and ws["request"]["to"]["counterparty_id"] == m.payees[0].counterparty_id
    assert ws["request"]["value"]["amount"] == "20.00"


def test_held_payment_is_a_warning_and_not_sent():
    out, _ = _run("leash", req(amount="14", item="Lamy ink + gift card"))
    b = out.trace["bank"]
    assert b["sent"] is False and "held" in b["note"] and b["would_send"]["path"] == TR
    assert "block" not in {e["level"] for e in out.trace["log"]}
    assert any(e["level"] == "warn" and e["message"].startswith("Leash holds") for e in out.trace["log"])


def test_bank_limit_refusal_carries_the_obp_error_body():
    out, _ = _run("bank", req(amount="20"))
    call = out.trace["bank"]["call"]
    assert out.trace["bank"]["sent"] is True and call["status"] == 400
    assert call["response"] == {"code": 400, "message": "OBP-30268: Counterparty Limit Validation Error."}
    assert any(e["source"] == "bank" and e["level"] == "block" and "OBP-30268" in e["message"]
               for e in out.trace["log"])


def test_unknown_payee_under_bank_is_the_add_payee_call_refused_403():
    out, _ = _run("bank", req(iban=THIEF))
    call = out.trace["bank"]["call"]
    assert call["path"].endswith(f"/{AGENT_VIEW_ID}/counterparties") and call["status"] == 403
    assert call["response"]["message"].startswith("OBP-30022")


def test_owner_access_sends_sepa():
    out, _ = _run("none", req(iban=THIEF))
    call = out.trace["bank"]["call"]
    assert out.paid and call["path"].endswith("/owner/transaction-request-types/SEPA/transaction-requests")
    assert call["request"]["to"] == {"iban": THIEF}


def test_expired_mandate_is_zeroed_first_and_logged():
    bank = SimBank()
    m = bank.bind_mandate(mandate())
    m = m.model_copy(update={"expires_at": now() - timedelta(minutes=1)})
    out = Executor(bank=bank, mandate=m, setting="bank").pay(req())
    assert out.trace["bank"]["call"]["status"] == 400
    assert any("expired" in e["message"] for e in out.trace["log"] if e["source"] == "leash")


def test_live_obp_trace_is_the_exact_request_and_answer_without_credentials():
    obp = FakeObp()
    obp.on("POST", TR_COUNTERPARTY, 400, {"code": 400, "message": "OBP-30268: Counterparty Limit Validation Error. "
                                                                   "max_single_amount is 15, amount is 20"})
    bank = ObpBank(CONFIG, transport=httpx.MockTransport(obp.handler))
    m = bound().model_copy(update={"approved_at": now()})
    out = Executor(bank=bank, mandate=m, setting="bank").pay(obp_pay(amount="20"))
    call = out.trace["bank"]["call"]
    assert out.trace["bank"]["mode"] == "live" and call["path"] == TR_COUNTERPARTY and call["status"] == 400
    assert call["request"] == obp.bodies("POST", TR_COUNTERPARTY)[0]  # exactly what went over the wire
    assert call["response"]["message"].endswith("max_single_amount is 15, amount is 20")
    text = json.dumps(out.trace)
    for secret in ("pw-owner", "pw-agent", "tok-robot", "tok-alice", "DirectLogin"):
        assert secret not in text, secret
    assert MERCHANT_IBAN in text


def test_scrub_redacts_credential_shapes_whatever_the_key():
    out = scrub({"m": "key sk_test_51AbCdEf used", "h": "DirectLogin token=abc.def", "ok": "spt_123"})
    assert out == {"m": f"key {REDACTED} used", "h": REDACTED, "ok": "spt_123"}


def test_trace_is_dropped_outside_a_payment():
    from leash import paytrace
    paytrace.bank_call("POST", "/x", {}, {}, 201, mode="sim", sent_at=0.0)  # no current trace: no-op
    assert paytrace.current() is None


def test_sim_trace_example_shapes_match_live():
    """Sim and live bank calls have the same keys, so the UI renders both the same way."""
    out, _ = _run("leash", req())
    assert set(out.trace) == {"bank", "stripe", "log"}
    assert set(out.trace["bank"]["call"]) == {"method", "path", "request", "response", "status"}
    assert SHOP in json.dumps(out.trace) and Decimal(out.trace["bank"]["call"]["request"]["value"]["amount"])
