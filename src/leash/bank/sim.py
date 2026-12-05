"""OBP-faithful simulator.

Reproduces the behaviour verified in the OBP-API source and the live sandbox:
- the owner view can pay any IBAN (SEPA);
- the restricted agent view pays only existing counterparties (COUNTERPARTY requests) and cannot
  create one (OBP-30022);
- counterparty limits are checked on every COUNTERPARTY request, counting past completed payments
  (OBP-30268).
It is labelled "simulated OBP" everywhere it is shown. The live adapter is `bank/obp.py`.
"""

from __future__ import annotations

import hashlib
import itertools
import time
from dataclasses import dataclass, field
from decimal import Decimal

from leash import paytrace
from leash.bank import codes, obp
from leash.bank.base import BankAdapter
from leash.models import BankResult, Mandate, PaymentRequest, now

OPENING_BALANCE = Decimal("500.00")


@dataclass
class _Limit:
    max_single_amount: Decimal
    max_total_amount: Decimal
    max_number_of_transactions: int
    paid_total: Decimal = Decimal(0)
    paid_count: int = 0


@dataclass
class _Counterparty:
    id: str
    name: str
    iban: str
    limit: _Limit


@dataclass
class SimBank(BankAdapter):
    mode: str = "sim"
    opening_balance: Decimal = OPENING_BALANCE
    _balance: Decimal = field(init=False)
    _ledger: list[dict] = field(init=False, default_factory=list)
    _counterparties: dict[str, _Counterparty] = field(init=False, default_factory=dict)
    _ids: itertools.count = field(init=False, default_factory=lambda: itertools.count(1))
    _bindings: dict[str, list[dict]] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._balance = self.opening_balance
        self._ledger = []
        self._counterparties = {}
        self._ids = itertools.count(1)

    def expire_mandate(self, mandate: Mandate) -> None:
        for p in mandate.payees:
            cp = self._counterparties.get(p.counterparty_id or "")
            if cp:
                cp.limit.max_single_amount = Decimal(0)
                cp.limit.max_total_amount = Decimal(0)
                cp.limit.max_number_of_transactions = 0

    def bind_mandate(self, mandate: Mandate) -> Mandate:
        payees = []
        calls: list[dict] = []
        self._bindings[mandate.id] = calls
        for p in mandate.payees:
            cp_id = f"cp-{next(self._ids):04d}"
            calls += _binding_calls(mandate, p.name, p.iban, cp_id)
            self._counterparties[cp_id] = _Counterparty(
                id=cp_id,
                name=p.name,
                iban=_norm(p.iban),
                limit=_Limit(
                    max_single_amount=mandate.max_per_payment,
                    max_total_amount=mandate.max_total,
                    max_number_of_transactions=mandate.max_payments,
                ),
            )
            payees.append(p.model_copy(update={"counterparty_id": cp_id}))
        calls.append(obp.binding_call(
            "The agent's restricted access (view)", "POST",
            f"/obp/v5.1.0{SIM_ACCOUNT_PATH}/views/{obp.CUSTOM_VIEW_MANAGER_ID}/target-views",
            obp.agent_view_definition(), None, None, self.mode, source="as created by obp_setup.py",
            note="The simulator enforces the same view: the agent cannot add a payee (OBP-30022)."))
        return mandate.model_copy(update={"payees": payees})

    def binding_calls(self, mandate_id: str) -> list[dict]:
        return list(self._bindings.get(mandate_id, []))

    def pay_as_owner(self, req: PaymentRequest) -> BankResult:
        call = obp.payment_call(SIM_ACCOUNT_PATH, req, None, as_agent=False)
        sent_at = time.monotonic()
        result = self._complete(req, request_type="SEPA")
        _trace(call, result, sent_at, "SEPA transaction request with the owner's access: no limits apply.")
        return result

    def pay_as_agent(self, req: PaymentRequest, mandate: Mandate) -> BankResult:
        sent_at = time.monotonic()
        bound = {p.counterparty_id for p in mandate.payees if p.counterparty_id}
        cp = next(
            (c for c in self._counterparties.values() if c.id in bound and c.iban == _norm(req.iban)),
            None,
        )
        if cp is None:
            # The executor tries to add the IBAN as a counterparty with the agent view: not allowed.
            call = obp.payment_call(SIM_ACCOUNT_PATH, req, None, as_agent=True)
            result = _reject(codes.NO_VIEW_PERMISSION, "COUNTERPARTY")
            _trace(call, result, sent_at, (f"Not a mandate payee: the agent view {obp.AGENT_VIEW_ID} asks the bank to "
                                           "add the IBAN as a payee. No transaction request is sent for it."))
            return result
        call = obp.payment_call(SIM_ACCOUNT_PATH, req, mandate, as_agent=True)
        call["request"]["to"]["counterparty_id"] = cp.id
        result = self._pay_counterparty(req, cp)
        _trace(call, result, sent_at, (f"COUNTERPARTY transaction request through the agent view {obp.AGENT_VIEW_ID}: "
                                       "the bank applies the mandate's counterparty limits."))
        return result

    def _pay_counterparty(self, req: PaymentRequest, cp: _Counterparty) -> BankResult:
        lim = cp.limit
        if (
            req.amount > lim.max_single_amount
            or lim.paid_total + req.amount > lim.max_total_amount
            or lim.paid_count + 1 > lim.max_number_of_transactions
        ):
            return _reject(codes.COUNTERPARTY_LIMIT, "COUNTERPARTY")
        # The bank records the payee it holds for the counterparty, not the name the agent typed.
        result = self._complete(req.model_copy(update={"payee_name": cp.name}), request_type="COUNTERPARTY")
        if result.ok:
            lim.paid_total += req.amount
            lim.paid_count += 1
        return result

    def payment_call(self, req: PaymentRequest, mandate: Mandate, as_agent: bool) -> dict:
        return obp.payment_call(SIM_ACCOUNT_PATH, req, mandate, as_agent, suffix="<random>")

    def balance(self) -> Decimal:
        return self._balance

    def ledger(self) -> list[dict]:
        return list(self._ledger)

    def _complete(self, req: PaymentRequest, request_type: str) -> BankResult:
        if req.currency.upper() != "EUR":
            # OBP converts currencies before checking limits; the demo account is EUR only, so it refuses.
            return BankResult(ok=False, status="REJECTED", error_message="Simulated demo account: EUR payments only",
                              request_type=request_type)
        if req.amount <= 0 or req.amount > self._balance:
            return BankResult(ok=False, status="REJECTED", error_message="Invalid amount or insufficient funds",
                              request_type=request_type)
        self._balance -= req.amount
        tx_id = f"tx-{next(self._ids):04d}"
        self._ledger.append(
            {
                "transaction_id": tx_id,
                "to_name": req.payee_name,
                "to_iban": _norm(req.iban),
                "amount": str(req.amount),
                "currency": req.currency,
                "description": req.reference,
                "at": now().isoformat(),
                "request_type": request_type,
            }
        )
        return BankResult(ok=True, status="COMPLETED", transaction_id=tx_id, request_type=request_type)


# HTTP status OBP answers each refusal with (docs/obp.md, error codes).
_HTTP = {codes.COUNTERPARTY_LIMIT: 400, codes.NO_VIEW_PERMISSION: 403, codes.COUNTERPARTY_NOT_FOUND: 404,
         codes.INSUFFICIENT_AUTHORISATION: 403}


def _answer(call: dict, result: BankResult) -> tuple[int, dict]:
    """The answer OBP gives for `call` when the outcome is `result`, in OBP's own shapes."""
    if result.ok:
        tx = result.transaction_id or ""
        return 201, {"id": f"tr-{tx}", "type": result.request_type, "status": result.status,
                     "transaction_ids": [tx], "challenges": []}
    status = _HTTP.get(result.error_code or "", 400)
    return status, {"code": status, "message": result.error_message or result.status}


def _trace(call: dict, result: BankResult, sent_at: float, note: str) -> None:
    status, body = _answer(call, result)
    paytrace.bank_call(call["method"], call["path"], call["request"], body, status, mode="sim", sent_at=sent_at,
                       note=f"{note} OBP simulator: same request, OBP-shaped answer.")


def _reject(code: str, request_type: str) -> BankResult:
    return BankResult(
        ok=False,
        status="REJECTED",
        error_code=code,
        error_message=codes.MESSAGES[code],
        request_type=request_type,
    )


SIM_ACCOUNT_PATH = "/banks/leash-sim-bank/accounts/leash-demo-account"


def _binding_calls(mandate: Mandate, name: str, iban: str, cp_id: str) -> list[dict]:
    """The calls the live adapter makes to bind one payee (bank/obp.py), with the bodies it sends and the
    shapes OBP answers with, as the simulator plays them. Labelled `mode: sim`."""
    shown = f"{name[:24]} #{hashlib.sha1(f'{mandate.id}{cp_id}'.encode()).hexdigest()[:6]}"  # as the live adapter names it
    cp_body = obp.counterparty_body(shown, iban, mandate.currency, f"Leash mandate {mandate.id}")
    cp_answer = {"counterparty_id": cp_id, "name": shown, "description": cp_body["description"],
                 "currency": mandate.currency, "created_by_user_id": "sim-owner",
                 "this_bank_id": "leash-sim-bank", "this_account_id": "leash-demo-account",
                 "this_view_id": obp.OWNER_VIEW_ID,
                 **{k: v for k, v in cp_body.items() if k.startswith("other_")},
                 "is_beneficiary": True, "bespoke": []}
    limit_body = obp.counterparty_limit_body(mandate.currency, mandate.max_per_payment, mandate.max_total,
                                             mandate.max_payments)
    limit_answer = {"counterparty_limit_id": f"lim-{cp_id}", "bank_id": "leash-sim-bank",
                    "account_id": "leash-demo-account", "view_id": obp.AGENT_VIEW_ID, "counterparty_id": cp_id,
                    **limit_body}
    return [
        obp.binding_call(f"Create the payee (counterparty): {name}", "POST",
                         f"/obp/v4.0.0{SIM_ACCOUNT_PATH}/{obp.OWNER_VIEW_ID}/counterparties", cp_body, cp_answer,
                         201, "sim", source="OBP simulator"),
        obp.binding_call(f"Set the limits: {name}, on view {obp.AGENT_VIEW_ID}", "POST",
                         f"/obp/v5.1.0{SIM_ACCOUNT_PATH}/views/{obp.AGENT_VIEW_ID}/counterparties/{cp_id}/limits",
                         limit_body, limit_answer, 201, "sim", source="OBP simulator"),
    ]


def _norm(iban: str) -> str:
    return iban.replace(" ", "").upper()
