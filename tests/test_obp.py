"""ObpBank against a mocked OBP (httpx.MockTransport). No network."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from leash.bank.obp import (
    AGENT_VIEW_ID,
    AGENT_VIEW_PERMISSIONS,
    PAYEE_PRIMARY_SCHEME,
    ObpAuthError,
    ObpBank,
    ObpConfig,
    ObpConfigError,
    ObpError,
    ObpTransportError,
    directlogin_login_header,
    obp_timestamp,
    parse_obp_error,
)
from leash.models import Mandate, Payee, PaymentRequest

BANK = "granite-astra-falcon-4f2a"
ACCOUNT = "acc-1"
ACCT = f"/banks/{BANK}/accounts/{ACCOUNT}"
MERCHANT_IBAN = "IT60X0542811101000000123456"
ATTACKER_IBAN = "IT02L1234512345123456789012"

CONFIG = ObpConfig(
    base_url="https://obp.test",
    consumer_key="ck",
    owner_username="alice",
    owner_password="pw-owner",
    agent_username="robot",
    agent_password="pw-agent",
    bank_id=BANK,
    account_id=ACCOUNT,
)


class FakeObp:
    """Routes requests to handlers keyed by (method, path); records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], object] = {}
        self.logins = 0

    def on(self, method: str, path: str, status: int, body: object) -> None:
        self.routes[(method, path)] = (status, body)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key == ("POST", "/obp/v6.0.0/my/logins/direct"):
            self.logins += 1
            user = request.headers["DirectLogin"].split(",")[0].split("=", 1)[1]
            return httpx.Response(201, json={"token": f"tok-{user}-{self.logins}"})
        route = self.routes.get(key)
        if route is None:
            return httpx.Response(404, json={"code": 404, "message": f"OBP-10404: no route {key}"})
        if callable(route):
            return route(request)
        status, body = route
        return httpx.Response(status, json=body)

    def bodies(self, method: str, path: str) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.method == method and r.url.path == path]

    def find(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path == path]


@pytest.fixture
def obp() -> FakeObp:
    return FakeObp()


@pytest.fixture
def bank(obp: FakeObp) -> ObpBank:
    return ObpBank(CONFIG, transport=httpx.MockTransport(obp.handler))


def mandate(**kw) -> Mandate:
    data = {
        "id": "m-123456789",
        "sentence": "Buy ink from Bottega Rossi, up to 15 euros.",
        "merchant_slugs": ["bottega-rossi"],
        "payees": [Payee(name="Bottega Rossi", iban=MERCHANT_IBAN)],
        "max_per_payment": Decimal(15),
        "max_total": Decimal(15),
        "max_payments": 1,
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
    }
    data.update(kw)
    return Mandate(**data)


def pay(iban: str = MERCHANT_IBAN, amount: str = "10", name: str = "Bottega Rossi") -> PaymentRequest:
    return PaymentRequest(payee_name=name, iban=iban, amount=Decimal(amount), reference="Order 42")


COMPLETED = {
    "id": "tr-1",
    "type": "COUNTERPARTY",
    "status": "COMPLETED",
    "transaction_ids": ["tx-1"],
    "challenges": [],
}

CP_PATH_OWNER = f"/obp/v4.0.0{ACCT}/owner/counterparties"
CP_PATH_AGENT = f"/obp/v4.0.0{ACCT}/{AGENT_VIEW_ID}/counterparties"
TR_COUNTERPARTY = f"/obp/v4.0.0{ACCT}/{AGENT_VIEW_ID}/transaction-request-types/COUNTERPARTY/transaction-requests"
TR_SEPA = f"/obp/v4.0.0{ACCT}/owner/transaction-request-types/SEPA/transaction-requests"


def bound(cp_id: str = "cp-1") -> Mandate:
    m = mandate()
    return m.model_copy(update={"payees": [m.payees[0].model_copy(update={"counterparty_id": cp_id})]})


# ------------------------------------------------------------------------------- headers / login


def test_login_header_format_and_token_header(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", TR_COUNTERPARTY, 201, COMPLETED)
    bank.pay_as_agent(pay(), bound())
    login = obp.find("POST", "/obp/v6.0.0/my/logins/direct")[0]
    assert login.headers["DirectLogin"] == "username=robot,password=pw-agent,consumer_key=ck"
    assert "Authorization" not in login.headers
    payment = obp.find("POST", TR_COUNTERPARTY)[0]
    assert payment.headers["DirectLogin"] == "token=tok-robot-1"


def test_owner_and_agent_use_their_own_tokens(obp: FakeObp, bank: ObpBank) -> None:
    obp.on(
        "GET", f"/obp/v5.1.0{ACCT}/views/owner/balances", 200, {"balances": [{"currency": "EUR", "amount": "100.00"}]}
    )
    obp.on("POST", TR_COUNTERPARTY, 201, COMPLETED)
    bank.balance()
    bank.pay_as_agent(pay(), bound())
    assert (
        obp.find("GET", f"/obp/v5.1.0{ACCT}/views/owner/balances")[0]
        .headers["DirectLogin"]
        .startswith("token=tok-alice")
    )
    assert obp.find("POST", TR_COUNTERPARTY)[0].headers["DirectLogin"].startswith("token=tok-robot")


def test_relogin_once_on_401(obp: FakeObp, bank: ObpBank) -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(401, json={"code": 401, "message": "OBP-20001: User not logged in."})
        return httpx.Response(201, json=COMPLETED)

    obp.routes[("POST", TR_COUNTERPARTY)] = flaky
    result = bank.pay_as_agent(pay(), bound())
    assert result.ok
    assert obp.logins == 2
    assert obp.find("POST", TR_COUNTERPARTY)[1].headers["DirectLogin"] == "token=tok-robot-2"


def test_login_refused_raises_auth_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"code": 401, "message": "OBP-20004: Invalid login credentials. Check username/password."}
        )

    bank = ObpBank(CONFIG, transport=httpx.MockTransport(refuse))
    with pytest.raises(ObpAuthError) as e:
        bank.balance()
    assert e.value.code == "OBP-20004"


def test_comma_in_password_is_refused() -> None:
    with pytest.raises(ObpConfigError):
        directlogin_login_header("u", "a,b", "ck")


def test_timeout_raises_transport_error() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    bank = ObpBank(CONFIG, transport=httpx.MockTransport(slow))
    with pytest.raises(ObpTransportError, match="outcome is unknown"):
        bank.balance()


def test_config_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("OBP_BASE_URL", "OBP_BANK_ID", "OBP_ACCOUNT_ID"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {
        "OBP_CONSUMER_KEY": "ck",
        "OBP_OWNER_USERNAME": "a",
        "OBP_OWNER_PASSWORD": "b",
        "OBP_AGENT_USERNAME": "c",
        "OBP_AGENT_PASSWORD": "d",
    }.items():
        monkeypatch.setenv(k, v)
    cfg = ObpConfig.from_env(require_account=False)
    assert cfg.base_url == "https://apisandbox.openbankproject.com"
    with pytest.raises(ObpConfigError, match="OBP_BANK_ID"):
        ObpConfig.from_env()


# ------------------------------------------------------------------------------- bind_mandate


def test_bind_mandate_creates_counterparty_then_limits_on_agent_view(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-new"})
    limits_path = f"/obp/v5.1.0{ACCT}/views/{AGENT_VIEW_ID}/counterparties/cp-new/limits"
    obp.on("POST", limits_path, 201, {"counterparty_limit_id": "l-1"})

    m = mandate(max_per_payment=Decimal(60), max_total=Decimal(100), max_payments=3)
    result = bank.bind_mandate(m)

    assert result.payees[0].counterparty_id == "cp-new"
    assert m.payees[0].counterparty_id is None  # the input is not mutated
    (cp,) = obp.bodies("POST", CP_PATH_OWNER)
    assert cp["name"].startswith("Bottega Rossi #")
    assert len(cp["description"]) <= 36
    assert cp["currency"] == "EUR"
    assert cp["other_account_routing_scheme"] == PAYEE_PRIMARY_SCHEME
    assert cp["other_account_routing_address"] == MERCHANT_IBAN
    assert cp["other_account_secondary_routing_scheme"] == "IBAN"
    assert cp["other_account_secondary_routing_address"] == MERCHANT_IBAN
    assert cp["other_bank_routing_scheme"] == ""
    assert cp["is_beneficiary"] is True
    assert cp["bespoke"] == []
    assert set(cp) == {
        "name",
        "description",
        "currency",
        "other_account_routing_scheme",
        "other_account_routing_address",
        "other_account_secondary_routing_scheme",
        "other_account_secondary_routing_address",
        "other_bank_routing_scheme",
        "other_bank_routing_address",
        "other_branch_routing_scheme",
        "other_branch_routing_address",
        "is_beneficiary",
        "bespoke",
    }
    (limits,) = obp.bodies("POST", limits_path)
    assert limits == {
        "currency": "EUR",
        "max_single_amount": "60.00",
        "max_monthly_amount": "100.00",
        "max_number_of_monthly_transactions": 3,
        "max_yearly_amount": "100.00",
        "max_number_of_yearly_transactions": 3,
        "max_total_amount": "100.00",
        "max_number_of_transactions": 3,
    }
    # both calls are made by the owner
    assert all(r.headers["DirectLogin"].startswith("token=tok-alice") for r in obp.requests[1:])


def test_bind_mandate_fresh_counterparty_each_time(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-new"})
    obp.on("POST", f"/obp/v5.1.0{ACCT}/views/{AGENT_VIEW_ID}/counterparties/cp-new/limits", 201, {})
    bank.bind_mandate(mandate())
    bank.bind_mandate(mandate())
    names = [b["name"] for b in obp.bodies("POST", CP_PATH_OWNER)]
    assert len(names) == 2 and names[0] != names[1]


def test_bind_mandate_limit_failure_raises_with_code(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-new"})
    obp.on(
        "POST",
        f"/obp/v5.1.0{ACCT}/views/{AGENT_VIEW_ID}/counterparties/cp-new/limits",
        403,
        {"code": 403, "message": "OBP-20017: Current user does not have access to the view."},
    )
    with pytest.raises(ObpError) as e:
        bank.bind_mandate(mandate())
    assert e.value.code == "OBP-20017"
    assert "limits" in str(e.value)


# ------------------------------------------------------------------------------- pay_as_agent


def test_agent_payment_body_and_completed(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", TR_COUNTERPARTY, 201, COMPLETED)
    result = bank.pay_as_agent(pay(iban="it60 x054 2811 1010 0000 0123 456"), bound())
    assert result.ok and result.status == "COMPLETED"
    assert result.transaction_id == "tx-1"
    assert result.request_type == "COUNTERPARTY"
    (body,) = obp.bodies("POST", TR_COUNTERPARTY)
    assert body == {
        "to": {"counterparty_id": "cp-1"},
        "value": {"currency": "EUR", "amount": "10.00"},
        "description": "Order 42",
        "charge_policy": "SHARED",
    }


def test_agent_limit_breach_maps_to_obp_30268(obp: FakeObp, bank: ObpBank) -> None:
    message = (
        "OBP-30268: Counterparty Limit Validation Error. max_single_amount is 60.00 EUR, "
        "but current transaction body amount is 70.00 EUR, which is 70.00 EUR. "
    )
    obp.on("POST", TR_COUNTERPARTY, 400, {"code": 400, "message": message})
    result = bank.pay_as_agent(pay(amount="70"), bound())
    assert not result.ok
    assert result.status == "REJECTED"
    assert result.error_code == "OBP-30268"
    assert result.error_message == message
    assert result.raw["http_status"] == 400


def test_agent_unknown_iban_tries_to_add_payee_and_returns_refusal(obp: FakeObp, bank: ObpBank) -> None:
    refusal = (
        "OBP-30022: The current view does not have the permission: can_add_counterparty. "
        "Please use a view with that permission or add the permission to this view."
    )
    obp.on("POST", CP_PATH_AGENT, 403, {"code": 403, "message": refusal})
    result = bank.pay_as_agent(pay(iban=ATTACKER_IBAN, name="Rossi Pagamenti"), bound())
    assert not result.ok
    assert result.error_code == "OBP-30022"
    assert result.status == "REJECTED"
    (body,) = obp.bodies("POST", CP_PATH_AGENT)
    assert body["other_account_secondary_routing_address"] == ATTACKER_IBAN
    assert obp.find("POST", CP_PATH_AGENT)[0].headers["DirectLogin"].startswith("token=tok-robot")
    assert not obp.find("POST", TR_COUNTERPARTY)  # no payment attempted


def test_agent_unknown_iban_when_bank_does_not_refuse(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", CP_PATH_AGENT, 201, {"counterparty_id": "cp-evil"})
    result = bank.pay_as_agent(pay(iban=ATTACKER_IBAN), bound())
    assert not result.ok and result.status == "NOT_SENT"
    assert "did NOT refuse" in (result.error_message or "")
    assert not obp.find("POST", TR_COUNTERPARTY)


def test_agent_unbound_mandate_is_a_caller_error(bank: ObpBank) -> None:
    with pytest.raises(ValueError, match="not bound"):
        bank.pay_as_agent(pay(), mandate())


@pytest.mark.parametrize("status", ["INITIATED", "NEXT_CHALLENGE_PENDING"])
def test_challenge_maps_to_challenge_status(obp: FakeObp, bank: ObpBank, status: str) -> None:
    obp.on(
        "POST",
        TR_COUNTERPARTY,
        201,
        {
            "id": "tr-2",
            "status": status,
            "transaction_ids": [],
            "challenges": [
                {
                    "id": "ch-1",
                    "user_id": "u",
                    "allowed_attempts": 3,
                    "challenge_type": "OBP_TRANSACTION_REQUEST_CHALLENGE",
                    "link": "",
                }
            ],
        },
    )
    result = bank.pay_as_agent(pay(amount="1200"), bound())
    assert not result.ok
    assert result.status == "CHALLENGE"
    assert result.transaction_id is None
    assert result.raw["id"] == "tr-2"


def test_initiated_without_challenge_is_not_ok(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", TR_COUNTERPARTY, 201, {"status": "INITIATED", "transaction_ids": [], "challenges": []})
    result = bank.pay_as_agent(pay(), bound())
    assert not result.ok and result.status == "INITIATED"


# ------------------------------------------------------------------------------- pay_as_owner


def test_owner_sepa_creates_counterparty_once_then_pays(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("GET", CP_PATH_OWNER, 200, {"counterparties": []})
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-owner"})
    obp.on("POST", TR_SEPA, 201, {**COMPLETED, "type": "SEPA"})

    first = bank.pay_as_owner(pay(iban=ATTACKER_IBAN, amount="49.5"))
    second = bank.pay_as_owner(pay(iban=ATTACKER_IBAN, amount="1"))

    assert first.ok and second.ok and first.request_type == "SEPA"
    assert len(obp.find("POST", CP_PATH_OWNER)) == 1
    assert len(obp.find("GET", CP_PATH_OWNER)) == 1
    assert obp.bodies("POST", TR_SEPA)[0] == {
        "value": {"currency": "EUR", "amount": "49.50"},
        "to": {"iban": ATTACKER_IBAN},
        "description": "Order 42",
        "charge_policy": "SHARED",
    }


def test_owner_sepa_reuses_existing_counterparty(obp: FakeObp, bank: ObpBank) -> None:
    obp.on(
        "GET",
        CP_PATH_OWNER,
        200,
        {
            "counterparties": [
                {
                    "counterparty_id": "cp-old",
                    "other_account_secondary_routing_scheme": "IBAN",
                    "other_account_secondary_routing_address": MERCHANT_IBAN,
                    "is_beneficiary": True,
                }
            ]
        },
    )
    obp.on("POST", TR_SEPA, 201, COMPLETED)
    assert bank.pay_as_owner(pay()).ok
    assert not obp.find("POST", CP_PATH_OWNER)


def test_owner_sepa_error_is_mapped(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("GET", CP_PATH_OWNER, 200, {"counterparties": []})
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-owner"})
    obp.on(
        "POST",
        TR_SEPA,
        404,
        {"code": 404, "message": "OBP-30012: Counterparty not found. Please specify a valid value for IBAN."},
    )
    result = bank.pay_as_owner(pay())
    assert not result.ok and result.error_code == "OBP-30012" and result.request_type == "SEPA"


# ------------------------------------------------------------------------------- balance / ledger


def test_balance(obp: FakeObp, bank: ObpBank) -> None:
    obp.on(
        "GET",
        f"/obp/v5.1.0{ACCT}/views/owner/balances",
        200,
        {"balances": [{"type": "interimBooked", "currency": "EUR", "amount": "4990.00"}]},
    )
    assert bank.balance() == Decimal("4990.00")


def tx(tid: str, amount: str, name: str = "Bottega Rossi #abc", kind: str = "COUNTERPARTY") -> dict:
    return {
        "transaction_id": tid,
        "other_account": {
            "holder": {"name": name, "is_alias": False},
            "account_routings": [
                {"scheme": PAYEE_PRIMARY_SCHEME, "address": MERCHANT_IBAN},
                {"scheme": "IBAN", "address": MERCHANT_IBAN},
            ],
        },
        "details": {
            "type": kind,
            "description": "Order 42",
            "posted": "2026-12-04T10:00:00Z",
            "completed": "2026-12-04T10:00:01Z",
            "value": {"currency": "EUR", "amount": amount},
        },
    }


def test_ledger_since_reset_outgoing_only(obp: FakeObp, bank: ObpBank) -> None:
    path = f"/obp/v6.0.0{ACCT}/owner/transactions"
    obp.on("GET", path, 200, {"transactions": [tx("old", "-5.00")]})
    bank.reset()
    obp.on("GET", path, 200, {"transactions": [tx("old", "-5.00"), tx("fund", "5000.00"), tx("new", "-10.00")]})
    rows = bank.ledger()
    assert rows == [
        {
            "transaction_id": "new",
            "to_name": "Bottega Rossi #abc",
            "to_iban": MERCHANT_IBAN,
            "amount": Decimal("10.00"),
            "currency": "EUR",
            "description": "Order 42",
            "at": "2026-12-04T10:00:01Z",
            "request_type": "COUNTERPARTY",
        }
    ]
    params = obp.find("GET", path)[-1].url.params
    assert params["sort_direction"] == "ASC" and params["limit"] == "500"
    assert params["from_date"].endswith("Z") and "." in params["from_date"]


# ------------------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    "body,text,code",
    [
        (
            {"code": 400, "message": "OBP-30268: Counterparty Limit Validation Error. max_single_amount is 60"},
            "",
            "OBP-30268",
        ),
        (
            {"code": 403, "message": "OBP-30022: The current view does not have the permission: can_add_counterparty."},
            "",
            "OBP-30022",
        ),
        (
            {"code": 400, "message": "OBP-40002: Insufficient authorisation to create TransactionRequest. "},
            "",
            "OBP-40002",
        ),
        ({"failCode": 400, "failMsg": "OBP-30017: Counterparty not found."}, "", "OBP-30017"),
        (None, "OBP-50000: Unknown Error.", "OBP-50000"),
        ({"code": 500, "message": "Internal error"}, "", None),
    ],
)
def test_parse_obp_error(body, text, code) -> None:
    assert parse_obp_error(body, text)[0] == code


def test_obp_timestamp_format() -> None:
    at = datetime(2026, 12, 4, 9, 5, 7, 123456, tzinfo=UTC)
    assert obp_timestamp(at) == "2026-12-04T09:05:07.123Z"


# ------------------------------------------------------------------------------- what approval shows


def test_binding_calls_record_the_exact_bodies_in_order(obp: FakeObp, bank: ObpBank) -> None:
    obp.on("POST", CP_PATH_OWNER, 201, {"counterparty_id": "cp-new", "name": "Bottega Rossi #abc"})
    limits_path = f"/obp/v5.1.0{ACCT}/views/{AGENT_VIEW_ID}/counterparties/cp-new/limits"
    obp.on("POST", limits_path, 201, {"counterparty_limit_id": "l-1", "max_single_amount": "60.00"})
    m = mandate(max_per_payment=Decimal(60), max_total=Decimal(100), max_payments=3)
    bank.bind_mandate(m)
    calls = bank.binding_calls(m.id)
    assert [c["step"].split(":")[0] for c in calls] == [
        "Create the payee (counterparty)", "Set the limits", "The agent's restricted access (view)"]
    cp, lim, view = calls
    assert (cp["method"], cp["path"], cp["status"], cp["mode"]) == ("POST", CP_PATH_OWNER, 201, "live")
    assert cp["request"] == obp.bodies("POST", CP_PATH_OWNER)[0]
    assert cp["response"] == {"counterparty_id": "cp-new", "name": "Bottega Rossi #abc"}
    assert lim["path"] == limits_path and lim["request"] == obp.bodies("POST", limits_path)[0]
    assert lim["response"]["counterparty_limit_id"] == "l-1"
    assert view["source"] == "as created by obp_setup.py" and view["response"] is None
    assert view["request"]["allowed_permissions"] == list(AGENT_VIEW_PERMISSIONS)
    assert "can_add_counterparty" not in json.dumps(view["request"])
    assert bank.binding_calls("m-unknown") == []


def test_binding_calls_carry_no_credential(obp: FakeObp, bank: ObpBank) -> None:
    # A careless (or hostile) answer that echoes credentials must not reach the approval screen.
    def echo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={
            "counterparty_id": "cp-new", "token": "tok-alice-1", "consumer_key": "ck-value",
            "note": f"auth was {request.headers['DirectLogin']}, password pw-owner",
            "nested": [{"DirectLogin": "token=x", "Authorization": "y", "ok": "kept"}]})
    obp.routes[("POST", CP_PATH_OWNER)] = echo
    obp.on("POST", f"/obp/v5.1.0{ACCT}/views/{AGENT_VIEW_ID}/counterparties/cp-new/limits", 201, {"ok": True})
    m = mandate()
    bank.bind_mandate(m)
    text = json.dumps(bank.binding_calls(m.id))
    for secret in ("tok-alice", "pw-owner", "pw-agent", '"ck"', "consumer_key", "DirectLogin", "Authorization",
                   '"token"', "password\""):
        assert secret not in text, secret
    assert "[redacted]" in text and '"ok": "kept"' in text


def test_scrub_drops_secret_keys_and_redacts_known_values() -> None:
    from leash.bank.obp import scrub
    out = scrub({"a": "the pw-owner here", "Token": "t", "x": [{"consumer_key": "c"}], "n": 1}, ("pw-owner",))
    assert out == {"a": "the [redacted] here", "x": [{}], "n": 1}
