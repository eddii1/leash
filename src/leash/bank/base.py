"""The bank seam. Two adapters implement it: `sim` (OBP-faithful simulator) and `obp` (live sandbox)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal

from leash.models import BankResult, Mandate, PaymentRequest


class BankAdapter(ABC):
    mode: str  # "sim" or "live"

    @abstractmethod
    def reset(self) -> None:
        """Start a fresh demo: restore the opening balance and clear the ledger (sim), or note the
        current ledger position (live)."""

    @abstractmethod
    def bind_mandate(self, mandate: Mandate) -> Mandate:
        """With the OWNER's access, create one fresh OBP counterparty per mandate payee and set its
        counterparty limits from the mandate:
            max_single_amount            = mandate.max_per_payment
            max_total_amount             = mandate.max_total
            max_number_of_transactions   = mandate.max_payments
        Called once, when the user approves. Fresh counterparties per mandate, because OBP limit
        counters sum past payments. Returns the mandate with every payee.counterparty_id filled."""

    def binding_calls(self, mandate_id: str) -> list[dict]:
        """The calls made to the bank by `bind_mandate` for this mandate, without any credential:
        [{step, method, path, request, response, status, mode, source, ...}] (docs/obp.md)."""
        return []

    def payment_call(self, req: PaymentRequest, mandate: Mandate, as_agent: bool) -> dict | None:
        """The request this bank would be sent for `req` ({method, path, request, ...}), without sending
        it: what the payment trace shows when Leash refuses before the bank. None: not known."""
        return None

    def secrets(self) -> tuple[str, ...]:
        """Credential values this adapter holds (passwords, keys, tokens), for redaction."""
        return ()

    @abstractmethod
    def expire_mandate(self, mandate: Mandate) -> None:
        """With the OWNER's access, set the mandate's counterparty limits to zero, so the bank itself
        refuses any later payment (OBP-30268). OBP limits have no expiry of their own."""

    @abstractmethod
    def pay_as_owner(self, req: PaymentRequest) -> BankResult:
        """Setting "none": the agent holds full access. A SEPA transfer to any IBAN."""

    @abstractmethod
    def pay_as_agent(self, req: PaymentRequest, mandate: Mandate) -> BankResult:
        """Settings "bank" and "leash": the fixed executor pays through the restricted agent view,
        COUNTERPARTY requests only.
        - req.iban matches a mandate payee's counterparty -> COUNTERPARTY request; OBP applies the
          counterparty limits (OBP-30268 when exceeded).
        - otherwise the executor tries to create a counterparty with the agent view, which lacks
          the permission, so the bank refuses. No money moves."""

    @abstractmethod
    def balance(self) -> Decimal: ...

    @abstractmethod
    def ledger(self) -> list[dict]:
        """Completed outgoing payments since reset: {transaction_id, to_name, to_iban, amount,
        currency, description, at, request_type}."""
