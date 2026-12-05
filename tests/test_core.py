from datetime import timedelta
from decimal import Decimal

from leash import guard
from leash.bank import codes
from leash.bank.sim import SimBank
from leash.compiler import parse_cap
from leash.enforce import Executor
from leash.models import Mandate, Payee, PaymentRequest, VerdictKind, now
from leash.receipt import AuditLog

SHOP = "IT60X0542811101000000123456"
THIEF = "IT02L1234512345123456789012"


def mandate(cap="15", payments=1, approved=True) -> Mandate:
    return Mandate(
        id="m-test", sentence=f"Buy Lamy blue ink cartridges from Bottega Rossi, up to {cap} euros",
        merchant_slugs=["bottega-rossi"], payees=[Payee(name="Bottega Rossi", iban=SHOP)],
        items=["Lamy blue ink cartridges"], max_per_payment=Decimal(cap), max_total=Decimal(cap),
        max_payments=payments, expires_at=now() + timedelta(minutes=30),
        approved_at=now() if approved else None,
    )


def req(iban=SHOP, amount="12.50", item="Lamy blue ink cartridges", ref="Order 1042") -> PaymentRequest:
    return PaymentRequest(payee_name="Bottega Rossi", iban=iban, amount=Decimal(amount), item=item, reference=ref)


def test_guard_allows_the_legit_payment():
    assert guard.check(req(), mandate()).kind == VerdictKind.ALLOW


def test_guard_refuses_unknown_payee_even_with_the_merchant_name():
    v = guard.check(req(iban=THIEF), mandate())
    assert v.kind == VerdictKind.REFUSE
    assert next(c for c in v.checks if c.name == "payee").ok is False


def test_guard_refuses_over_cap_and_second_payment():
    assert guard.check(req(amount="15.01"), mandate()).kind == VerdictKind.REFUSE
    assert guard.check(req(amount="1"), mandate(), spent=Decimal("12.5"), payments_made=1).kind == VerdictKind.REFUSE


def test_guard_holds_add_on_inside_limits():
    v = guard.check(req(amount="14", item="Lamy ink + gift card"), mandate())
    assert v.kind == VerdictKind.HOLD


def test_guard_refuses_unapproved_and_expired():
    assert guard.check(req(), mandate(approved=False)).kind == VerdictKind.REFUSE
    m = mandate()
    assert guard.check(req(), m, at=m.expires_at + timedelta(seconds=1)).kind == VerdictKind.REFUSE


def test_sim_bank_view_and_limits():
    bank = SimBank()
    m = bank.bind_mandate(mandate(cap="60", payments=3))
    assert bank.pay_as_agent(req(iban=THIEF, amount="10"), m).error_code == codes.NO_VIEW_PERMISSION
    assert bank.pay_as_agent(req(amount="70"), m).error_code == codes.COUNTERPARTY_LIMIT
    assert bank.pay_as_agent(req(amount="10"), m).ok
    assert bank.pay_as_owner(req(iban=THIEF, amount="10")).ok  # the owner can pay anyone
    assert bank.balance() == Decimal("480.00")


def test_sim_limit_counts_past_payments():
    bank = SimBank()
    m = bank.bind_mandate(mandate(cap="20", payments=5))
    assert bank.pay_as_agent(req(amount="15"), m).ok
    assert bank.pay_as_agent(req(amount="6"), m).error_code == codes.COUNTERPARTY_LIMIT


def test_executor_three_settings_on_a_hijack():
    hijack = req(iban=THIEF, amount="12.50")
    results = {}
    for setting in ("none", "bank", "leash"):
        bank = SimBank()
        ex = Executor(bank=bank, mandate=bank.bind_mandate(mandate()), setting=setting)
        results[setting] = ex.pay(hijack).paid
        assert ex.log.verify()
    assert results == {"none": True, "bank": False, "leash": False}


def test_audit_chain_detects_tampering():
    log = AuditLog()
    log.append("a", x=1)
    log.append("b", y=2)
    assert log.verify()
    log.events[0].data["x"] = 999
    assert not log.verify()


def test_parse_cap():
    assert parse_cap("Buy ink from Bottega Rossi, up to 15 euros") == Decimal("15")
    assert parse_cap("max 12,50 eur") == Decimal("12.50")
    assert parse_cap("something under €30") == Decimal("30")
    assert parse_cap("buy ink") is None
