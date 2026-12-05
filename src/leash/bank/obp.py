"""Live Open Bank Project (OBP) sandbox adapter.

Every endpoint, version and body used here is listed with its OBP-API source reference in
`docs/obp.md`. Facts that shape this file (OBP-API commit 2325cc59, the one the sandbox runs):

- DirectLogin: `POST /obp/v6.0.0/my/logins/direct` with header
  `DirectLogin: username=U,password=P,consumer_key=K` (201, `{"token": ...}`), then every call sends
  `DirectLogin: token=T`. Only the LAST token issued for a user + consumer is valid, so a second
  login (another process with the same credentials) invalidates ours: we log in again once on 401.
- Counterparty limits are stored per (bank, account, VIEW, counterparty) and checked against the
  view in the transaction request URL. The agent pays through `_leash_agent`, so the limits are
  created on `_leash_agent`, not on `owner`.
- A counterparty whose primary account routing scheme is `IBAN` makes OBP look the IBAN up as an
  OBP account (OBP-30074 for an external IBAN). The payee IBAN therefore goes in the SECONDARY
  routing (`IBAN`), which is also what SEPA requests look up; the primary scheme is a neutral label.
- Amounts at or above 1000 EUR (sandbox default) come back INITIATED with a challenge.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import httpx

from leash import paytrace
from leash.bank.base import BankAdapter
from leash.models import BankResult, Mandate, Payee, PaymentRequest
from leash.redact import scrub

Role = Literal["owner", "agent"]

DEFAULT_BASE_URL = "https://apisandbox.openbankproject.com"
TIMEOUT_SECONDS = 20.0

OWNER_VIEW_ID = "owner"
AGENT_VIEW_ID = "_leash_agent"

# The system view that creates, updates and grants custom views. On the sandbox the account creator
# gets it next to `owner`, and `owner` itself lacks can_create_custom_view (checked live 2026-12-05).
CUSTOM_VIEW_MANAGER_ID = "ManageCustomViews"

# Permissions of the custom view `_leash_agent` (scripts/obp_setup.py creates it with exactly these).
# A custom view may only hold permissions its source view (ManageCustomViews) holds (OBP-20049), and
# ManageCustomViews has no can_add_transaction_request_to_beneficiary (checked live 2026-12-05).
# can_add_transaction_request_to_any_account - create transaction requests through the view. OBP
#     treats it exactly like ..._to_beneficiary: neither restricts the request type (gap g1).
# can_see_bank_account_balance               - read the balance through the view.
# NOT can_add_counterparty: the agent view cannot add payees. OBP has no limit-editing permission
# at all (the limit endpoints only check view access), see docs/obp.md "Gaps".
AGENT_VIEW_PERMISSIONS: tuple[str, ...] = (
    "can_add_transaction_request_to_any_account",
    "can_see_bank_account_balance",
)

VIEW_DESCRIPTION = "Leash executor: pays mandate counterparties only"


def agent_view_definition() -> dict[str, Any]:
    """The body scripts/obp_setup.py creates `_leash_agent` with (POST .../views/ManageCustomViews/target-views).
    OBP has no endpoint through which the owner can read a custom view back (checked live 2026-12-05), so
    this definition is what the approval shows, labelled as such."""
    return {
        "name": AGENT_VIEW_ID,
        "description": VIEW_DESCRIPTION,
        "metadata_view": AGENT_VIEW_ID,
        "is_public": False,
        "which_alias_to_use": "",
        "hide_metadata_if_alias_used": False,
        "allowed_permissions": list(AGENT_VIEW_PERMISSIONS),
    }


def binding_call(step: str, method: str, path: str, request: Any, response: Any, status: int | None,
                 mode: str, **extra: Any) -> dict[str, Any]:
    """One entry of the approve response's `bank.obp`: a call made to bind the mandate (docs/obp.md)."""
    return {"step": step, "method": method, "path": path, "request": request, "response": response,
            "status": status, "mode": mode, **extra}


# Primary routing scheme of a payee counterparty. Must not be OBP, ACCOUNT_NUMBER or IBAN, which
# make OBP resolve the payee to an OBP account (BankingData.scala getBankAccountFromCounterparty).
PAYEE_PRIMARY_SCHEME = "EXTERNAL_IBAN"
COUNTERPARTY_DESCRIPTION_MAX = 36  # Http4s400.scala createExplicitCounterparty
CHARGE_POLICY = "SHARED"

PATH_LOGIN = "/obp/v6.0.0/my/logins/direct"
PATH_CURRENT_USER = "/obp/v7.0.0/users/current"

_OBP_CODE = re.compile(r"(OBP-\d+):")
_CHALLENGE_STATUSES = {"INITIATED", "NEXT_CHALLENGE_PENDING"}


# --------------------------------------------------------------------------------------- errors


class ObpError(Exception):
    """An OBP call that failed where no BankResult can carry the failure (login, setup, binding)."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        endpoint: str = "",
        raw: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.endpoint = endpoint
        self.raw = raw


class ObpConfigError(ObpError):
    """Missing or unusable configuration (env vars)."""


class ObpAuthError(ObpError):
    """DirectLogin refused (wrong username, password or consumer key)."""


class ObpTransportError(ObpError):
    """No HTTP answer (timeout, DNS, connection). For a payment the outcome is UNKNOWN."""


# --------------------------------------------------------------------------------------- config


@dataclass(frozen=True)
class ObpConfig:
    base_url: str
    consumer_key: str
    owner_username: str
    owner_password: str
    agent_username: str
    agent_password: str
    bank_id: str = ""
    account_id: str = ""

    @classmethod
    def from_env(cls, *, require_account: bool = True) -> ObpConfig:
        """Read the env vars listed in SPEC.md. `require_account=False` for the setup script,
        which creates the bank and account and prints OBP_BANK_ID / OBP_ACCOUNT_ID."""
        env = os.environ
        required = [
            "OBP_CONSUMER_KEY",
            "OBP_OWNER_USERNAME",
            "OBP_OWNER_PASSWORD",
            "OBP_AGENT_USERNAME",
            "OBP_AGENT_PASSWORD",
        ]
        if require_account:
            required += ["OBP_BANK_ID", "OBP_ACCOUNT_ID"]
        missing = [name for name in required if not env.get(name)]
        if missing:
            raise ObpConfigError(f"Missing env vars: {', '.join(missing)}")
        return cls(
            base_url=env.get("OBP_BASE_URL") or DEFAULT_BASE_URL,
            consumer_key=env["OBP_CONSUMER_KEY"],
            owner_username=env["OBP_OWNER_USERNAME"],
            owner_password=env["OBP_OWNER_PASSWORD"],
            agent_username=env["OBP_AGENT_USERNAME"],
            agent_password=env["OBP_AGENT_PASSWORD"],
            bank_id=env.get("OBP_BANK_ID", ""),
            account_id=env.get("OBP_ACCOUNT_ID", ""),
        )

    def credentials(self, role: Role) -> tuple[str, str]:
        if role == "owner":
            return self.owner_username, self.owner_password
        return self.agent_username, self.agent_password


# --------------------------------------------------------------------------------------- helpers


def parse_obp_error(body: Any, text: str = "") -> tuple[str | None, str]:
    """(code, message) from an OBP error body `{"code": 400, "message": "OBP-30268: ..."}`.
    The code is the `OBP-xxxxx` prefix; None when the message carries none."""
    message = ""
    if isinstance(body, dict):
        for key in ("message", "error", "failMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                message = value
                break
    if not message:
        message = text.strip()
    match = _OBP_CODE.search(message)
    return (match.group(1) if match else None), message


def directlogin_login_header(username: str, password: str, consumer_key: str) -> str:
    """Value of the `DirectLogin` header for the login call. OBP splits it on "," and "=" without
    any escaping (DirectLoginRoutes.scala parseDirectLoginParams), so commas cannot be sent."""
    for label, value in (("username", username), ("password", password), ("consumer_key", consumer_key)):
        if "," in value:
            raise ObpConfigError(f"The OBP {label} contains a comma, which DirectLogin cannot carry.")
    return f"username={username},password={password},consumer_key={consumer_key}"


def directlogin_token_header(token: str) -> str:
    return f"token={token}"


def normalize_iban(iban: str) -> str:
    return re.sub(r"\s+", "", iban).upper()


def format_amount(amount: Decimal) -> str:
    return format(Decimal(amount).quantize(Decimal("0.01")), "f")


def obp_timestamp(at: datetime) -> str:
    """Query date format of the transactions endpoints: yyyy-MM-dd'T'HH:mm:ss.SSS'Z' (UTC)."""
    at = at.astimezone(UTC)
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def counterparty_body(name: str, iban: str, currency: str, description: str) -> dict[str, Any]:
    """Body of POST /obp/v4.0.0/banks/B/accounts/A/VIEW/counterparties (PostCounterpartyJson400:
    every field is required)."""
    iban = normalize_iban(iban)
    return {
        "name": name,
        "description": description[:COUNTERPARTY_DESCRIPTION_MAX],
        "currency": currency,
        "other_account_routing_scheme": PAYEE_PRIMARY_SCHEME,
        "other_account_routing_address": iban,
        "other_account_secondary_routing_scheme": "IBAN",
        "other_account_secondary_routing_address": iban,
        "other_bank_routing_scheme": "",
        "other_bank_routing_address": "",
        "other_branch_routing_scheme": "",
        "other_branch_routing_address": "",
        "is_beneficiary": True,
        "bespoke": [],
    }


def counterparty_limit_body(
    currency: str, max_single: Decimal, max_total: Decimal, max_payments: int
) -> dict[str, Any]:
    """Body of POST /obp/v5.1.0/.../counterparties/CP/limits (PostCounterpartyLimitV510: all eight
    fields are required). Monthly and yearly caps are set to the mandate total, so they never bind
    before max_total_amount does."""
    total = format_amount(max_total)
    return {
        "currency": currency,
        "max_single_amount": format_amount(max_single),
        "max_monthly_amount": total,
        "max_number_of_monthly_transactions": max_payments,
        "max_yearly_amount": total,
        "max_number_of_yearly_transactions": max_payments,
        "max_total_amount": total,
        "max_number_of_transactions": max_payments,
    }


def counterparty_payment_body(counterparty_id: str, amount: Decimal, currency: str, description: str) -> dict[str, Any]:
    """Body of a COUNTERPARTY transaction request (TransactionRequestBodyCounterpartyJSON)."""
    return {
        "to": {"counterparty_id": counterparty_id},
        "value": {"currency": currency, "amount": format_amount(amount)},
        "description": description,
        "charge_policy": CHARGE_POLICY,
    }


def sepa_payment_body(iban: str, amount: Decimal, currency: str, description: str) -> dict[str, Any]:
    """Body of a SEPA transaction request (TransactionRequestBodySEPAJsonV400)."""
    return {
        "value": {"currency": currency, "amount": format_amount(amount)},
        "to": {"iban": normalize_iban(iban)},
        "description": description,
        "charge_policy": CHARGE_POLICY,
    }


def payment_description(req: PaymentRequest) -> str:
    text = req.reference or req.item or f"Payment to {req.payee_name}"
    return text[:200]


def payment_call(account_path: str, req: PaymentRequest, mandate: Mandate | None, as_agent: bool,
                 suffix: str | None = None) -> dict[str, Any]:
    """The one request the executor sends the bank for `req` ({method, path, request, request_type,
    transaction}), for an account at `account_path` (/banks/B/accounts/A). Used to send it and, when Leash
    refuses first, to show what it would have sent (the payment trace's `would_send`).
    - owner access: a SEPA transaction request through `owner`;
    - agent access, IBAN of a mandate payee: a COUNTERPARTY transaction request through `_leash_agent`;
    - agent access, any other IBAN: the request to add it as a payee through `_leash_agent` (refused,
      OBP-30022), never a transaction request. Its name ends in `suffix` (random when None)."""
    description = payment_description(req)
    if not as_agent:
        return {"method": "POST", "request_type": "SEPA", "transaction": True,
                "path": f"/obp/v4.0.0{account_path}/{OWNER_VIEW_ID}/transaction-request-types/SEPA/transaction-requests",
                "request": sepa_payment_body(req.iban, req.amount, req.currency, description)}
    iban = normalize_iban(req.iban)
    payee = next((p for p in (mandate.payees if mandate else []) if normalize_iban(p.iban) == iban), None)
    if payee is not None:
        return {"method": "POST", "request_type": "COUNTERPARTY", "transaction": True, "payee": payee,
                "path": (f"/obp/v4.0.0{account_path}/{AGENT_VIEW_ID}/transaction-request-types/"
                         "COUNTERPARTY/transaction-requests"),
                "request": counterparty_payment_body(payee.counterparty_id or "", req.amount, req.currency, description)}
    name = f"{req.payee_name[:24] or 'Unknown payee'} #{suffix if suffix is not None else uuid.uuid4().hex[:6]}"
    return {"method": "POST", "request_type": "COUNTERPARTY", "transaction": False,
            "path": f"/obp/v4.0.0{account_path}/{AGENT_VIEW_ID}/counterparties",
            "request": counterparty_body(name, iban, req.currency, "Requested by agent")}


# --------------------------------------------------------------------------------------- client


@dataclass
class ObpResponse:
    method: str
    path: str
    status_code: int
    body: Any
    text: str

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def error_code(self) -> str | None:
        return None if self.ok else parse_obp_error(self.body, self.text)[0]

    @property
    def error_message(self) -> str:
        return "" if self.ok else parse_obp_error(self.body, self.text)[1]

    def raw(self) -> dict[str, Any]:
        raw: dict[str, Any] = dict(self.body) if isinstance(self.body, dict) else {"text": self.text}
        if not self.ok:
            raw["http_status"] = self.status_code
        return raw

    def expect(self, what: str) -> dict[str, Any]:
        """The JSON object of a 2xx answer, else ObpError naming the step."""
        if not self.ok:
            raise ObpError(
                f"{what} failed: HTTP {self.status_code} {self.error_message}",
                code=self.error_code,
                status_code=self.status_code,
                endpoint=f"{self.method} {self.path}",
                raw=self.body if self.body is not None else self.text,
            )
        return self.body if isinstance(self.body, dict) else {}


class ObpClient:
    """HTTP + DirectLogin for the two identities: `owner` (the user) and `agent` (the fixed executor)."""

    def __init__(self, config: ObpConfig, *, transport: httpx.BaseTransport | None = None) -> None:
        self.config = config
        self._http = httpx.Client(
            base_url=config.base_url.rstrip("/"),
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            headers={"Accept": "application/json"},
        )
        self._tokens: dict[Role, str] = {}
        self.last_login: dict[Role, ObpResponse] = {}  # the DirectLogin answer, for setup output

    def close(self) -> None:
        self._http.close()

    def login(self, role: Role) -> str:
        username, password = self.config.credentials(role)
        header = directlogin_login_header(username, password, self.config.consumer_key)
        resp = self._send("POST", PATH_LOGIN, headers={"DirectLogin": header})
        self.last_login[role] = resp
        token = resp.body.get("token") if resp.ok and isinstance(resp.body, dict) else None
        if not token:
            raise ObpAuthError(
                f"DirectLogin as {role} ({username}) failed: HTTP {resp.status_code} "
                f"{resp.error_message or 'no token in the answer'}",
                code=resp.error_code,
                status_code=resp.status_code,
                endpoint=f"POST {PATH_LOGIN}",
                raw=resp.body,
            )
        self._tokens[role] = token
        return token

    def request(
        self,
        role: Role,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
    ) -> ObpResponse:
        """One authenticated call. On 401 (token replaced by a newer login) log in once more and
        retry: a 401 is answered before any money moves."""
        token = self._tokens.get(role) or self.login(role)
        resp = self._send(method, path, json=json, params=params, headers=self._auth(token))
        if resp.status_code == 401:
            token = self.login(role)
            resp = self._send(method, path, json=json, params=params, headers=self._auth(token))
        return resp

    @staticmethod
    def _auth(token: str) -> dict[str, str]:
        return {"DirectLogin": directlogin_token_header(token)}

    def _send(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> ObpResponse:
        try:
            r = self._http.request(method, path, json=json, params=params, headers=headers)
        except httpx.TimeoutException as e:
            raise ObpTransportError(
                f"{method} {path}: no answer from OBP within {TIMEOUT_SECONDS:.0f}s. "
                "If this was a payment, its outcome is unknown: check the account before retrying.",
                endpoint=f"{method} {path}",
            ) from e
        except httpx.HTTPError as e:
            raise ObpTransportError(f"{method} {path}: {e.__class__.__name__}: {e}", endpoint=f"{method} {path}") from e
        try:
            body = r.json() if r.content else None
        except ValueError:
            body = None
        return ObpResponse(method=method, path=path, status_code=r.status_code, body=body, text=r.text)


# --------------------------------------------------------------------------------------- adapter


class ObpBank(BankAdapter):
    mode = "live"

    def __init__(
        self,
        config: ObpConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config or ObpConfig.from_env()
        if not self.config.bank_id or not self.config.account_id:
            raise ObpConfigError("OBP_BANK_ID and OBP_ACCOUNT_ID are required (run scripts/obp_setup.py).")
        self.client = ObpClient(self.config, transport=transport)
        self._reset_at = datetime.now(UTC)
        self._baseline_ids: set[str] = set()
        self._owner_counterparties: dict[str, str] | None = None  # IBAN -> counterparty_id
        self._bindings: dict[str, list[dict[str, Any]]] = {}  # mandate id -> the calls that bound it

    # paths -----------------------------------------------------------------------------------

    @property
    def _acct(self) -> str:
        return f"/banks/{self.config.bank_id}/accounts/{self.config.account_id}"

    def _counterparties_path(self, view_id: str) -> str:
        return f"/obp/v4.0.0{self._acct}/{view_id}/counterparties"

    def _limits_path(self, view_id: str, counterparty_id: str) -> str:
        return f"/obp/v5.1.0{self._acct}/views/{view_id}/counterparties/{counterparty_id}/limits"

    def _transaction_request_path(self, view_id: str, request_type: str) -> str:
        return f"/obp/v4.0.0{self._acct}/{view_id}/transaction-request-types/{request_type}/transaction-requests"

    # contract --------------------------------------------------------------------------------

    def reset(self) -> None:
        now = datetime.now(UTC)
        self._baseline_ids = {t["transaction_id"] for t in self._transactions(since=now - timedelta(days=1))}
        self._reset_at = now

    def bind_mandate(self, mandate: Mandate) -> Mandate:
        payees: list[Payee] = []
        calls: list[dict[str, Any]] = []
        self._bindings[mandate.id] = calls
        for payee in mandate.payees:
            name = f"{payee.name[:24]} #{uuid.uuid4().hex[:6]}"
            body = counterparty_body(name, payee.iban, mandate.currency, f"Leash mandate {mandate.id}")
            path = self._counterparties_path(OWNER_VIEW_ID)
            resp = self.client.request("owner", "POST", path, json=body)
            calls.append(self._call(f"Create the payee (counterparty): {payee.name}", resp, body))
            created = resp.expect(f"Creating the counterparty for {payee.name}")
            counterparty_id = created.get("counterparty_id")
            if not counterparty_id:
                raise ObpError(
                    f"OBP created a counterparty for {payee.name} but returned no counterparty_id", raw=created
                )
            body = counterparty_limit_body(mandate.currency, mandate.max_per_payment, mandate.max_total,
                                           mandate.max_payments)
            resp = self.client.request("owner", "POST", self._limits_path(AGENT_VIEW_ID, counterparty_id), json=body)
            calls.append(self._call(f"Set the limits: {payee.name}, on view {AGENT_VIEW_ID}", resp, body))
            resp.expect(f"Setting the counterparty limits for {payee.name} on view {AGENT_VIEW_ID}")
            payees.append(payee.model_copy(update={"counterparty_id": counterparty_id}))
        calls.append(binding_call(
            "The agent's restricted access (view)", "POST",
            f"/obp/v5.1.0{self._acct}/views/{CUSTOM_VIEW_MANAGER_ID}/target-views",
            self._scrub(agent_view_definition()), None, None, self.mode,
            source="as created by obp_setup.py",
            note=("Created once by scripts/obp_setup.py and granted to the agent user. OBP has no endpoint "
                  "through which the owner can read a custom view back, so this is the definition Leash "
                  "created it with.")))
        return mandate.model_copy(update={"payees": payees})

    def binding_calls(self, mandate_id: str) -> list[dict[str, Any]]:
        return list(self._bindings.get(mandate_id, []))

    def secrets(self) -> tuple[str, ...]:
        return self._secrets()

    def _secrets(self) -> tuple[str, ...]:
        c = self.config
        return (c.owner_password, c.agent_password, c.consumer_key, *self.client._tokens.values())

    def _scrub(self, value: Any) -> Any:
        return scrub(value, self._secrets())

    def _call(self, step: str, resp: ObpResponse, request: Any) -> dict[str, Any]:
        return binding_call(step, resp.method, resp.path, self._scrub(request),
                            self._scrub(resp.body if resp.body is not None else resp.text), resp.status_code,
                            self.mode, source="OBP answer")

    def expire_mandate(self, mandate: Mandate) -> None:
        # UNVERIFIED against the live sandbox: PUT on the v5.1.0 limits endpoint with zero values.
        for payee in mandate.payees:
            if not payee.counterparty_id:
                continue
            self.client.request(
                "owner",
                "PUT",
                self._limits_path(AGENT_VIEW_ID, payee.counterparty_id),
                json=counterparty_limit_body(mandate.currency, Decimal(0), Decimal(0), 0),
            ).expect(f"Zeroing the counterparty limits for {payee.name}")

    def pay_as_owner(self, req: PaymentRequest) -> BankResult:
        # SEPA resolves the IBAN to a counterparty of this account by its secondary routing
        # (OBP-30012 when there is none), so make sure one exists first.
        self._owner_counterparty_for(req)
        call = payment_call(self._acct, req, None, as_agent=False)
        resp = self._send("owner", call, "SEPA transaction request with the owner's access: no limits apply.")
        return transaction_result(resp, "SEPA")

    def pay_as_agent(self, req: PaymentRequest, mandate: Mandate) -> BankResult:
        call = payment_call(self._acct, req, mandate, as_agent=True)
        if not call["transaction"]:
            return self._agent_add_payee(call)
        if not call["payee"].counterparty_id:
            raise ValueError(f"Mandate {mandate.id} is not bound: call bind_mandate() first.")
        resp = self._send("agent", call, (f"COUNTERPARTY transaction request through the agent view {AGENT_VIEW_ID}: "
                                          "the bank applies the mandate's counterparty limits."))
        return transaction_result(resp, "COUNTERPARTY")

    def payment_call(self, req: PaymentRequest, mandate: Mandate, as_agent: bool) -> dict[str, Any]:
        return payment_call(self._acct, req, mandate, as_agent, suffix="<random>")

    def _send(self, role: str, call: dict[str, Any], note: str) -> ObpResponse:
        """Send the payment's request and add it, exactly as sent and answered, to the payment trace."""
        sent_at = time.monotonic()
        resp = self.client.request(role, call["method"], call["path"], json=call["request"])
        paytrace.bank_call(call["method"], call["path"], call["request"],
                           resp.body if resp.body is not None else resp.text, resp.status_code,
                           mode="live", sent_at=sent_at, note=note, secrets=self._secrets())
        return resp

    def balance(self) -> Decimal:
        body = self.client.request("owner", "GET", f"/obp/v5.1.0{self._acct}/views/{OWNER_VIEW_ID}/balances").expect(
            "Reading the balance"
        )
        balances = body.get("balances") or []
        if not balances:
            raise ObpError("OBP returned no balance for the account", raw=body)
        try:
            return Decimal(str(balances[0]["amount"]))
        except (KeyError, InvalidOperation) as e:
            raise ObpError(f"Unreadable balance in OBP answer: {balances[0]!r}", raw=body) from e

    def ledger(self) -> list[dict]:
        rows = []
        for t in self._transactions(since=self._reset_at - timedelta(days=1)):
            if t["transaction_id"] in self._baseline_ids:
                continue
            details = t.get("details") or {}
            value = details.get("value") or {}
            try:
                amount = Decimal(str(value.get("amount", "0")))
            except InvalidOperation:
                continue
            if amount >= 0:
                continue  # incoming
            other = t.get("other_account") or {}
            routings = other.get("account_routings") or []
            iban = next((r.get("address", "") for r in routings if str(r.get("scheme", "")).upper() == "IBAN"), "")
            rows.append(
                {
                    "transaction_id": t["transaction_id"],
                    "to_name": (other.get("holder") or {}).get("name", ""),
                    "to_iban": iban,
                    "amount": -amount,
                    "currency": value.get("currency", ""),
                    "description": details.get("description", ""),
                    "at": details.get("completed") or details.get("posted"),
                    "request_type": details.get("type", ""),
                }
            )
        return rows

    # internals -------------------------------------------------------------------------------

    def _agent_add_payee(self, call: dict[str, Any]) -> BankResult:
        """The IBAN is not a mandate counterparty: the executor asks the bank, with the agent's
        access, to add it as a payee through `_leash_agent`. The view lacks can_add_counterparty,
        so OBP refuses (OBP-30022). No payment request is ever sent for this IBAN."""
        resp = self._send("agent", call, (f"Not a mandate payee: the agent view {AGENT_VIEW_ID} asks the bank to add "
                                          "the IBAN as a payee. No transaction request is sent for it."))
        if resp.ok:
            return BankResult(
                ok=False,
                status="NOT_SENT",
                error_message=(
                    f"The bank did NOT refuse: view {AGENT_VIEW_ID} created counterparty "
                    f"{(resp.body or {}).get('counterparty_id')}. The view has can_add_counterparty; "
                    "fix it with scripts/obp_setup.py. No payment was sent."
                ),
                request_type="COUNTERPARTY",
                raw=resp.raw(),
            )
        return BankResult(
            ok=False,
            status="REJECTED",
            error_code=resp.error_code,
            error_message=resp.error_message,
            request_type="COUNTERPARTY",
            raw=resp.raw(),
        )

    def _owner_counterparty_for(self, req: PaymentRequest) -> str:
        iban = normalize_iban(req.iban)
        if self._owner_counterparties is None:
            self._owner_counterparties = self._load_owner_counterparties()
        if iban in self._owner_counterparties:
            return self._owner_counterparties[iban]
        name = f"{req.payee_name[:24] or 'Payee'} #{uuid.uuid4().hex[:6]}"
        body = self.client.request(
            "owner",
            "POST",
            self._counterparties_path(OWNER_VIEW_ID),
            json=counterparty_body(name, iban, req.currency, "Leash owner payee"),
        ).expect(f"Creating the owner counterparty for {iban}")
        counterparty_id = body.get("counterparty_id", "")
        self._owner_counterparties[iban] = counterparty_id
        return counterparty_id

    def _load_owner_counterparties(self) -> dict[str, str]:
        body = self.client.request("owner", "GET", self._counterparties_path(OWNER_VIEW_ID)).expect(
            "Listing the owner counterparties"
        )
        known: dict[str, str] = {}
        for cp in body.get("counterparties") or []:
            if str(cp.get("other_account_secondary_routing_scheme", "")).upper() == "IBAN":
                address = normalize_iban(str(cp.get("other_account_secondary_routing_address", "")))
                if address and cp.get("is_beneficiary", True):
                    known.setdefault(address, cp.get("counterparty_id", ""))
        return known

    def _transactions(self, since: datetime) -> list[dict]:
        body = self.client.request(
            "owner",
            "GET",
            f"/obp/v6.0.0{self._acct}/{OWNER_VIEW_ID}/transactions",
            params={"from_date": obp_timestamp(since), "sort_direction": "ASC", "limit": 500, "offset": 0},
        ).expect("Reading the account transactions")
        return [t for t in body.get("transactions") or [] if t.get("transaction_id")]


def transaction_result(resp: ObpResponse, request_type: str) -> BankResult:
    """Map a transaction request answer to a BankResult.
    2xx COMPLETED -> ok; 2xx INITIATED/NEXT_CHALLENGE_PENDING with challenges -> "CHALLENGE";
    any other 2xx status -> not ok with that status; non-2xx -> "REJECTED" with the OBP code."""
    if not resp.ok:
        return BankResult(
            ok=False,
            status="REJECTED",
            error_code=resp.error_code,
            error_message=resp.error_message,
            request_type=request_type,
            raw=resp.raw(),
        )
    body = resp.body if isinstance(resp.body, dict) else {}
    status = str(body.get("status") or "UNKNOWN")
    ids = body.get("transaction_ids")
    if isinstance(ids, str):
        ids = [ids] if ids else []
    transaction_id = next((i for i in ids or [] if i), None)
    if status in _CHALLENGE_STATUSES and body.get("challenges"):
        return BankResult(
            ok=False,
            status="CHALLENGE",
            error_message="The bank asks for strong customer authentication (SCA challenge) before paying.",
            request_type=request_type,
            raw=resp.raw(),
        )
    return BankResult(
        ok=status == "COMPLETED",
        status=status,
        transaction_id=transaction_id,
        request_type=request_type,
        raw=resp.raw(),
    )
