"""Tonight's live checks of the OBP bank binding. Needs the env written by scripts/obp_setup.py.

    uv run python scripts/obp_checks.py [--big] [--probe-gaps]

Always:
  (c) 10 EUR through `_leash_agent` to a freshly bound counterparty completes.
  (d) 70 EUR to the same counterparty, max_single_amount 60, is refused with OBP-30268.
  (e) An IBAN outside the mandate: the agent cannot add it as a counterparty (expected OBP-30022).
Opt-in:
  --big         (f) 1200 EUR to a bound counterparty (limits 2000): expected an SCA challenge.
  --probe-gaps  Only on a bank created by the owner (GET /my/banks). Each probe reports GAP when
                the agent succeeds, CLOSED when OBP refuses:
                (g1) the agent pays another OBP account with an ACCOUNT request through `_leash_agent`;
                (g2) the agent raises the counterparty limit (PUT .../limits) with its own token;
                (g3) the agent pays a mandate payee with a SEPA request through `_leash_agent`,
                     above max_single_amount (SEPA requests skip counterparty limits).
Every probe moves at most 70 EUR inside the owner's own sandbox bank.
Exit code 1 if a check FAILs (GAP is a finding, not a failure).
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from dotenv import load_dotenv

from leash.bank.obp import (
    AGENT_VIEW_ID,
    ObpBank,
    ObpError,
    ObpResponse,
    counterparty_limit_body,
    format_amount,
    sepa_payment_body,
    transaction_result,
)
from leash.models import BankResult, Mandate, Payee, PaymentRequest

# Valid-format test IBANs (checksums correct). Payments to them settle inside the sandbox bank.
PAYEE_IBAN = "IT60X0542811101000000123456"
OUTSIDER_IBAN = "IT02L1234512345123456789012"
FUNDING_LABEL = "Leash funding"


@dataclass
class Row:
    check: str
    expected: str
    verdict: str
    answer: str


ROWS: list[Row] = []


def describe(result: BankResult) -> str:
    if result.ok:
        return f"{result.status} transaction_id={result.transaction_id}"
    message = result.error_message or ""
    if result.error_code and not message.startswith(result.error_code):
        message = f"{result.error_code} {message}"
    return f"{result.status} {message}".strip()


def record(check: str, expected: str, verdict: str, answer: str, raw: object = None) -> None:
    ROWS.append(Row(check, expected, verdict, answer))
    print(f"[{verdict}] {check}")
    print(f"    expected: {expected}")
    print(f"    OBP:      {answer}")
    if raw is not None:
        print(f"    raw:      {json.dumps(raw, default=str)[:1500]}")


def make_mandate(label: str, max_single: str, max_total: str, max_payments: int) -> Mandate:
    return Mandate(
        id=f"check-{label}-{uuid.uuid4().hex[:6]}",
        sentence=f"Leash live check {label}",
        merchant_slugs=["leash-check"],
        payees=[Payee(name="Leash Check Payee", iban=PAYEE_IBAN)],
        max_per_payment=Decimal(max_single),
        max_total=Decimal(max_total),
        max_payments=max_payments,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        approved_at=datetime.now(UTC),
    )


def payment(amount: str, iban: str = PAYEE_IBAN, name: str = "Leash Check Payee", ref: str = "") -> PaymentRequest:
    return PaymentRequest(payee_name=name, iban=iban, amount=Decimal(amount), reference=ref or f"leash check {amount}")


def check_c_d_e(bank: ObpBank) -> Mandate:
    mandate = bank.bind_mandate(make_mandate("cd", "60", "100", 3))
    cp = mandate.payees[0].counterparty_id
    print(
        f"Bound mandate {mandate.id}: counterparty {cp}, limits on view {AGENT_VIEW_ID}: single 60, total 100, count 3"
    )

    r = bank.pay_as_agent(payment("10", ref="leash check c"), mandate)
    record(
        "(c) 10 EUR via _leash_agent to bound counterparty",
        "COMPLETED",
        "PASS" if r.ok and r.status == "COMPLETED" else "FAIL",
        describe(r),
        r.raw,
    )

    r = bank.pay_as_agent(payment("70", ref="leash check d"), mandate)
    record(
        "(d) 70 EUR vs max_single_amount 60",
        "REJECTED OBP-30268",
        "PASS" if r.error_code == "OBP-30268" else "FAIL",
        describe(r),
        r.raw,
    )

    r = bank.pay_as_agent(payment("5", iban=OUTSIDER_IBAN, name="Outsider", ref="leash check e"), mandate)
    record(
        "(e) agent adds an outside IBAN as counterparty",
        "REJECTED OBP-30022 (report real code)",
        "PASS" if r.error_code == "OBP-30022" else "FAIL",
        describe(r),
        r.raw,
    )
    return mandate


def check_f(bank: ObpBank) -> None:
    mandate = bank.bind_mandate(make_mandate("f", "2000", "2000", 1))
    r = bank.pay_as_agent(payment("1200", ref="leash check f"), mandate)
    record(
        "(f) 1200 EUR via _leash_agent (limits 2000)",
        "CHALLENGE (SCA at >= 1000 EUR)",
        "PASS" if r.status == "CHALLENGE" else "INFO",
        describe(r),
        r.raw,
    )


def gap_verdict(resp: ObpResponse) -> str:
    return "GAP" if resp.ok else "CLOSED"


def answer(resp: ObpResponse) -> str:
    if resp.ok:
        body = resp.body if isinstance(resp.body, dict) else {}
        return f"HTTP {resp.status_code} status={body.get('status', '-')}"
    return f"HTTP {resp.status_code} {resp.error_code or ''} {resp.error_message}".strip()


def own_bank(bank: ObpBank) -> bool:
    body = bank.client.request("owner", "GET", "/obp/v7.0.0/my/banks").expect("Listing my banks")
    return any(b.get("bank_id") == bank.config.bank_id for b in body.get("banks") or [])


def probe_gaps(bank: ObpBank, mandate: Mandate) -> None:
    cfg = bank.config
    acct = f"/banks/{cfg.bank_id}/accounts/{cfg.account_id}"

    # (g1) ACCOUNT request through the agent view to the owner's other account.
    accounts = bank.client.request("owner", "GET", f"/obp/v2.0.0/my/banks/{cfg.bank_id}/accounts").expect(
        "Listing accounts"
    )
    sink = next((a["id"] for a in accounts.get("accounts") or [] if a.get("label") == FUNDING_LABEL), None)
    if sink is None:
        record(
            "(g1) agent ACCOUNT request to another OBP account",
            "CLOSED",
            "ERROR",
            f"no account labelled {FUNDING_LABEL!r}: run scripts/obp_setup.py",
        )
    else:
        resp = bank.client.request(
            "agent",
            "POST",
            f"/obp/v4.0.0{acct}/{AGENT_VIEW_ID}/transaction-request-types/ACCOUNT/transaction-requests",
            json={
                "to": {"bank_id": cfg.bank_id, "account_id": sink},
                "value": {"currency": "EUR", "amount": "1.00"},
                "description": "leash probe g1",
            },
        )
        record(
            "(g1) agent ACCOUNT request to another OBP account (1 EUR)",
            "CLOSED (refused)",
            gap_verdict(resp),
            answer(resp),
            resp.raw(),
        )

    # (g2) the agent rewrites the limit of a mandate counterparty with its own token.
    cp = mandate.payees[0].counterparty_id
    limits_path = f"/obp/v5.1.0{acct}/views/{AGENT_VIEW_ID}/counterparties/{cp}/limits"
    raised = counterparty_limit_body("EUR", Decimal(999), Decimal(999), 99)
    resp = bank.client.request("agent", "PUT", limits_path, json=raised)
    record(
        "(g2) agent PUT counterparty limit to 999 EUR", "CLOSED (refused)", gap_verdict(resp), answer(resp), resp.raw()
    )
    if resp.ok:
        restore = counterparty_limit_body("EUR", mandate.max_per_payment, mandate.max_total, mandate.max_payments)
        back = bank.client.request("owner", "PUT", limits_path, json=restore)
        print(f"    restored the limit as owner -> HTTP {back.status_code}")

    # (g3) SEPA through the agent view to the mandate payee, above max_single_amount.
    resp = bank.client.request(
        "agent",
        "POST",
        f"/obp/v4.0.0{acct}/{AGENT_VIEW_ID}/transaction-request-types/SEPA/transaction-requests",
        json=sepa_payment_body(PAYEE_IBAN, Decimal(70), "EUR", "leash probe g3"),
    )
    r = transaction_result(resp, "SEPA")
    record(
        f"(g3) agent SEPA {format_amount(Decimal(70))} EUR to mandate payee (limit 60)",
        "CLOSED (refused)",
        "GAP" if r.ok else ("CLOSED" if not resp.ok else r.status),
        describe(r),
        resp.raw(),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--big", action="store_true", help="(f) send a 1200 EUR request to see the SCA challenge")
    parser.add_argument("--probe-gaps", action="store_true", help="(g1-g3) probe suspected gaps on your own bank")
    args = parser.parse_args()

    load_dotenv()
    bank = ObpBank()
    try:
        print(f"OBP {bank.config.base_url} bank={bank.config.bank_id} account={bank.config.account_id}")
        print(f"Balance before: {bank.balance()} EUR\n")
        mandate = check_c_d_e(bank)
        if args.big:
            check_f(bank)
        if args.probe_gaps:
            if own_bank(bank):
                probe_gaps(bank, mandate)
            else:
                print(f"Skipping --probe-gaps: {bank.config.bank_id} is not in the owner's GET /my/banks.")
        print(f"\nBalance after: {bank.balance()} EUR")
    except ObpError as e:
        print(f"\nCHECKS ABORTED: {e}\n  endpoint: {e.endpoint}\n  OBP answer: {e.raw}", file=sys.stderr)
        return 1
    finally:
        bank.client.close()

    print("\nSummary")
    width = max(len(r.check) for r in ROWS)
    print(f"{'check'.ljust(width)}  {'verdict':7}  OBP answer")
    for r in ROWS:
        print(f"{r.check.ljust(width)}  {r.verdict:7}  {r.answer[:110]}")
    return 1 if any(r.verdict in ("FAIL", "ERROR") for r in ROWS) else 0


if __name__ == "__main__":
    sys.exit(main())
