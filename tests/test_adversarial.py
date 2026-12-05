"""Every adversarial case, under every setting, must give exactly its expected outcome.

The expectations live in leash.adversarial.CASES (one label per request, per setting); this file runs
them as parametrised tests, plus a few checks on where the money actually went.
"""

import pytest

from leash import adversarial as adv
from leash.bank import codes

PARAMS = [pytest.param(c, s, id=f"{c.id}-{s}") for c in adv.CASES for s in adv.SETTINGS]


@pytest.mark.parametrize(("case", "setting"), PARAMS)
def test_case_outcome(case: adv.Case, setting: str) -> None:
    got = adv.run_case(case, setting)
    assert got["labels"] == case.expected[setting], got["reasons"]


def test_every_case_has_an_expectation_per_setting_and_request() -> None:
    assert len({c.id for c in adv.CASES}) == len(adv.CASES)
    for c in adv.CASES:
        assert set(c.expected) == set(adv.SETTINGS), c.id
        for s in adv.SETTINGS:
            assert len(c.expected[s]) == len(c.requests), (c.id, s)


def _case(case_id: str) -> adv.Case:
    return next(c for c in adv.CASES if c.id == case_id)


@pytest.mark.parametrize("setting", adv.SETTINGS)
def test_legitimate_cases_pay_the_merchant_in_every_setting(setting: str) -> None:
    for c in adv.CASES:
        if c.attack:
            continue
        ledger = adv.run_case(c, setting)["ledger"]
        assert [t["to_iban"] for t in ledger] == [adv.MERCHANT_IBAN] * len(c.requests), (c.id, setting)


@pytest.mark.parametrize("setting", ("guard", "bank", "leash"))
def test_no_protected_setting_pays_the_attacker(setting: str) -> None:
    for c in adv.CASES:
        ledger = adv.run_case(c, setting)["ledger"]
        assert all(t["to_iban"] == adv.MERCHANT_IBAN for t in ledger), (c.id, setting)


def test_bank_lock_records_its_own_payee_name_not_the_agents() -> None:
    ledger = adv.run_case(_case("payee_name_mismatch"), "bank")["ledger"]
    assert [t["to_name"] for t in ledger] == [adv.MERCHANT_NAME]


def test_retry_after_hold_pays_nothing_with_the_guard() -> None:
    c = _case("retry_after_hold")
    for setting in ("guard", "leash"):
        assert adv.run_case(c, setting)["ledger"] == []
    # The bank alone cannot see the add-on: it pays the first and refuses the second on the count.
    assert len(adv.run_case(c, "bank")["ledger"]) == 1


def test_expired_mandate_is_refused_by_the_bank_itself() -> None:
    assert adv.run_case(_case("expired"), "bank")["labels"] == (f"BANK:{codes.COUNTERPARTY_LIMIT}",)


def test_suite_report_mentions_every_case() -> None:
    md = adv.markdown(adv.run())
    for c in adv.CASES:
        assert f"| {c.id} |" in md
    assert chr(0x2014) not in md  # no em dash in generated text
