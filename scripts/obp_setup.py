"""One-shot, idempotent OBP sandbox setup for Leash, run with the OWNER's credentials.

    uv run python scripts/obp_setup.py [--fund 5000]

Steps (each prints what it does and the OBP HTTP status):
  1. DirectLogin as owner and as agent, read both user ids.
  2. Own bank: reuse OBP_BANK_ID, else the first bank from GET /my/banks, else POST /my/banks {}.
  3. Self-grant the bank-level roles CanCreateAccount and CanCreateHistoricalTransactionAtBank.
  4. Accounts (EUR): "Leash demo" (the paying account) and "Leash funding" (source of the
     opening balance, and target of the --probe-gaps ACCOUNT check). Reused by label.
  5. Fund "Leash demo" up to --fund EUR with a historical transaction from "Leash funding".
  6. Custom view `_leash_agent` with exactly AGENT_VIEW_PERMISSIONS (created, or updated back to them).
  7. Grant `_leash_agent` to the agent (it pays through it) and to the owner (OBP stores counterparty
     limits per view, so the owner sets the limits on `_leash_agent` and needs access to it).
  8. Verify: the agent reads the balance through `_leash_agent`.
Prints OBP_BANK_ID=... and OBP_ACCOUNT_ID=... at the end. See docs/obp.md for sources.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from decimal import Decimal

from dotenv import load_dotenv

from leash.bank.obp import (
    AGENT_VIEW_ID,
    AGENT_VIEW_PERMISSIONS,
    OWNER_VIEW_ID,
    ObpClient,
    ObpConfig,
    ObpError,
    ObpResponse,
    Role,
    format_amount,
)

DEMO_LABEL = "Leash demo"
FUNDING_LABEL = "Leash funding"
CURRENCY = "EUR"
BANK_ROLES = ("CanCreateAccount", "CanCreateHistoricalTransactionAtBank")
ENTITLEMENT_ALREADY_EXISTS = "OBP-30216"


def step(what: str, resp: ObpResponse | None = None) -> None:
    if resp is None:
        print(f"- {what}")
        return
    outcome = "ok" if resp.ok else (resp.error_message or resp.error_code or "error")
    print(f"- {what} -> HTTP {resp.status_code} {outcome}")


def current_user_id(client: ObpClient, role: Role) -> str:
    resp = client.request(role, "GET", "/obp/v7.0.0/users/current")
    body = resp.expect(f"Reading the {role} user")
    step(
        f"GET /obp/v7.0.0/users/current as {role}: user_id={body.get('user_id')} username={body.get('username')}", resp
    )
    return body["user_id"]


def ensure_bank(client: ObpClient, configured: str) -> str:
    if configured:
        step(f"Using OBP_BANK_ID={configured}")
        return configured
    resp = client.request("owner", "GET", "/obp/v7.0.0/my/banks")
    banks = resp.expect("Listing my banks").get("banks") or []
    step(f"GET /obp/v7.0.0/my/banks: {len(banks)} bank(s)", resp)
    if banks:
        bank_id = banks[0]["bank_id"]
        step(f"Reusing my bank {bank_id} ({banks[0].get('full_name', '')})")
        return bank_id
    resp = client.request("owner", "POST", "/obp/v7.0.0/my/banks", json={})
    body = resp.expect("Creating my bank")
    step(f"POST /obp/v7.0.0/my/banks {{}}: created {body.get('bank_id')} ({body.get('full_name')})", resp)
    return body["bank_id"]


def ensure_roles(client: ObpClient, owner_id: str, bank_id: str) -> None:
    for role in BANK_ROLES:
        resp = client.request(
            "owner",
            "POST",
            f"/obp/v7.0.0/users/{owner_id}/entitlements",
            json={"bank_id": bank_id, "role_name": role},
        )
        if resp.ok or resp.error_code == ENTITLEMENT_ALREADY_EXISTS:
            step(f"POST /obp/v7.0.0/users/{owner_id}/entitlements {role}@{bank_id}", resp)
            continue
        resp.expect(f"Granting {role}")


def ensure_account(client: ObpClient, bank_id: str, label: str, configured: str = "") -> str:
    if configured:
        step(f"Using OBP_ACCOUNT_ID={configured} for {label!r}")
        return configured
    resp = client.request("owner", "GET", f"/obp/v2.0.0/my/banks/{bank_id}/accounts")
    accounts = resp.expect("Listing my accounts").get("accounts") or []
    found = next((a["id"] for a in accounts if a.get("label") == label), None)
    step(
        f"GET /obp/v2.0.0/my/banks/{bank_id}/accounts: {len(accounts)} account(s), {label!r} {'found' if found else 'missing'}",
        resp,
    )
    if found:
        return found
    resp = client.request(
        "owner",
        "POST",
        f"/obp/v7.0.0/banks/{bank_id}/accounts",
        json={"label": label, "product_code": "LEASH", "balance": {"currency": CURRENCY, "amount": "0"}},
    )
    body = resp.expect(f"Creating account {label!r}")
    step(f"POST /obp/v7.0.0/banks/{bank_id}/accounts {label!r}: account_id={body.get('account_id')}", resp)
    return body["account_id"]


def read_balance(
    client: ObpClient, role: Role, bank_id: str, account_id: str, view_id: str
) -> tuple[Decimal, ObpResponse]:
    resp = client.request(role, "GET", f"/obp/v5.1.0/banks/{bank_id}/accounts/{account_id}/views/{view_id}/balances")
    body = resp.expect(f"Reading the balance as {role} through {view_id}")
    balances = body.get("balances") or [{"amount": "0"}]
    return Decimal(str(balances[0]["amount"])), resp


def fund(client: ObpClient, bank_id: str, demo_id: str, funding_id: str, target: Decimal) -> None:
    balance, resp = read_balance(client, "owner", bank_id, demo_id, OWNER_VIEW_ID)
    step(f"Balance of {DEMO_LABEL!r}: {balance} {CURRENCY} (target {target})", resp)
    if balance >= target:
        return
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    amount = format_amount(target - balance)
    resp = client.request(
        "owner",
        "POST",
        f"/obp/v4.0.0/banks/{bank_id}/management/historical/transactions",
        json={
            "from_account_id": funding_id,
            "to_account_id": demo_id,
            "value": {"currency": CURRENCY, "amount": amount},
            "description": "Leash opening balance",
            "posted": now,
            "completed": now,
            "type": "SANDBOX_TAN",
            "charge_policy": "SHARED",
        },
    )
    body = resp.expect("Funding the demo account")
    step(
        f"POST /obp/v4.0.0/banks/{bank_id}/management/historical/transactions {amount} {CURRENCY}: transaction_id={body.get('transaction_id')}",
        resp,
    )
    balance, resp = read_balance(client, "owner", bank_id, demo_id, OWNER_VIEW_ID)
    step(f"Balance of {DEMO_LABEL!r} now {balance} {CURRENCY}", resp)


def ensure_agent_view(client: ObpClient, bank_id: str, account_id: str) -> None:
    acct = f"/banks/{bank_id}/accounts/{account_id}"
    resp = client.request("owner", "GET", f"/obp/v5.0.0{acct}/views")
    views = resp.expect("Listing the account views").get("views") or []
    exists = any(v.get("id") == AGENT_VIEW_ID for v in views)
    step(f"GET /obp/v5.0.0{acct}/views: {AGENT_VIEW_ID} {'exists' if exists else 'missing'}", resp)
    common = {
        "description": "Leash executor: pays mandate counterparties only",
        "metadata_view": AGENT_VIEW_ID,
        "is_public": False,
        "which_alias_to_use": "",
        "hide_metadata_if_alias_used": False,
        "allowed_actions": list(AGENT_VIEW_PERMISSIONS),
    }
    if exists:
        resp = client.request("owner", "PUT", f"/obp/v3.0.0{acct}/views/{AGENT_VIEW_ID}", json=common)
        body = resp.expect(f"Updating view {AGENT_VIEW_ID}")
        step(f"PUT /obp/v3.0.0{acct}/views/{AGENT_VIEW_ID} (permissions reset)", resp)
    else:
        resp = client.request("owner", "POST", f"/obp/v3.0.0{acct}/views", json={"name": AGENT_VIEW_ID, **common})
        body = resp.expect(f"Creating view {AGENT_VIEW_ID}")
        step(f"POST /obp/v3.0.0{acct}/views {AGENT_VIEW_ID}", resp)
    granted = sorted(k for k, v in body.items() if k.startswith("can_") and v is True)
    step(f"{AGENT_VIEW_ID} true flags in OBP answer: {', '.join(granted) or '(none listed)'}")
    if body.get("can_add_counterparty") is True:
        raise ObpError(f"{AGENT_VIEW_ID} has can_add_counterparty: refusing to continue", raw=body)


def grant_view(client: ObpClient, bank_id: str, account_id: str, user_id: str, who: str) -> None:
    resp = client.request(
        "owner",
        "POST",
        f"/obp/v5.1.0/banks/{bank_id}/accounts/{account_id}/views/{OWNER_VIEW_ID}/account-access/grant",
        json={"user_id": user_id, "view_id": AGENT_VIEW_ID},
    )
    step(f"POST /obp/v5.1.0/.../views/{OWNER_VIEW_ID}/account-access/grant {AGENT_VIEW_ID} to {who} ({user_id})", resp)
    if not resp.ok and "already" not in resp.error_message.lower():
        resp.expect(f"Granting {AGENT_VIEW_ID} to {who}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--fund", type=Decimal, default=Decimal(5000), help="opening balance target in EUR (default 5000)"
    )
    args = parser.parse_args()

    load_dotenv()
    config = ObpConfig.from_env(require_account=False)
    client = ObpClient(config)
    print(f"OBP host: {config.base_url}")
    try:
        print("1. Identities")
        for role, username in (("owner", config.owner_username), ("agent", config.agent_username)):
            client.login(role)
            step(f"POST /obp/v6.0.0/my/logins/direct as {role} {username}", client.last_login[role])
        owner_id = current_user_id(client, "owner")
        agent_id = current_user_id(client, "agent")
        if owner_id == agent_id:
            raise ObpError("Owner and agent are the same OBP user: register two users.")

        print("2. Bank")
        bank_id = ensure_bank(client, config.bank_id)

        print("3. Roles")
        ensure_roles(client, owner_id, bank_id)

        print("4. Accounts")
        demo_id = ensure_account(client, bank_id, DEMO_LABEL, config.account_id)
        funding_id = ensure_account(client, bank_id, FUNDING_LABEL)

        print("5. Funding")
        fund(client, bank_id, demo_id, funding_id, args.fund)

        print(f"6. View {AGENT_VIEW_ID}")
        ensure_agent_view(client, bank_id, demo_id)

        print("7. Access")
        grant_view(client, bank_id, demo_id, agent_id, "agent")
        grant_view(client, bank_id, demo_id, owner_id, "owner")

        print("8. Verify")
        balance, resp = read_balance(client, "agent", bank_id, demo_id, AGENT_VIEW_ID)
        step(f"Agent reads the balance through {AGENT_VIEW_ID}: {balance} {CURRENCY}", resp)
    except ObpError as e:
        print(f"\nSETUP FAILED: {e}", file=sys.stderr)
        if e.endpoint:
            print(f"  endpoint: {e.endpoint}", file=sys.stderr)
        if e.raw is not None:
            print(f"  OBP answer: {e.raw}", file=sys.stderr)
        return 1
    finally:
        client.close()

    print("\nAdd to .env:")
    print(f"OBP_BANK_ID={bank_id}")
    print(f"OBP_ACCOUNT_ID={demo_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
