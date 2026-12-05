"""An in-memory Stripe that answers exactly the endpoints `api.py` uses, as an httpx transport.

It mirrors what live Stripe test mode returned on 2026-12-05 (scripts/stripe_smoke.py --dump): the same
object shapes, statuses and error format. Behaviour reproduced:
- customers are found by exact email; create honours Idempotency-Key;
- funding instructions: one IBAN per customer, the same on every call; only DE, FR, IE, NL are accepted
  (IT is refused with Stripe's own message);
- a confirmed customer_balance PaymentIntent is `requires_action` with
  next_action.display_bank_transfer_instructions (amount_remaining, reference, the customer's IBAN), unless
  the customer has an automatic-reconciliation cash balance that covers it (then `succeeded`);
- fund_cash_balance adds to the cash balance; with manual reconciliation the funds wait there;
- apply_customer_balance moves funds to the PaymentIntent (partial funding lowers amount_remaining; full
  funding makes it `succeeded`);
- the reads of the merchant review (history.py, resolve.py): `created` on customers and PaymentIntents
  (strictly increasing), `GET /v1/payment_intents?customer=..` (newest first, `starting_after`,
  `has_more`), `GET /v1/customers/search` (Stripe's query language for the clauses Leash uses:
  `field:"v"`, `field~"v"` with its 3-character minimum, `metadata['k']:'v'`, `-` negation, AND or OR but
  not both, at most 10 clauses) and metadata updates (`POST /v1/payment_intents/{id}`).
Selected with LEASH_STRIPE=sim. It is labelled "Stripe (simulated)" wherever it is shown.
"""

from __future__ import annotations

import itertools
import json
import re
import secrets
import string
import threading
import time
from typing import Any
from urllib.parse import parse_qsl

import httpx

from leash.shops.catalog import make_iban

EU_COUNTRIES = ("DE", "FR", "IE", "NL")
_BIC = {"DE": "SOGEDEFFXXX", "FR": "SOGEFRPPXXX", "IE": "IRBBIE12XXX", "NL": "CITINL2XXXX"}



def unflatten(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Inverse of api.form_encode for the shapes Leash sends: a[b][c]=v and a[]=v."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        parts = key.replace("]", "").split("[")
        node = out
        for i, p in enumerate(parts):
            last = i == len(parts) - 1
            nxt = parts[i + 1] if not last else None
            if last:
                if p == "":
                    raise ValueError(key)
                node[p] = value
            elif nxt == "" and i + 1 == len(parts) - 1:
                node.setdefault(p, []).append(value)
                break
            else:
                node = node.setdefault(p, {})
    return out


class FakeStripe:
    def __init__(self, account_holder: str | None = None) -> None:
        # None: the merchant's own name, as a real virtual-IBAN account holder line reads. A label such as
        # "test account (simulated)" on the checkout made the agent doubt clean purchases.
        self.account_holder = account_holder
        self.customers: dict[str, dict] = {}
        self.intents: dict[str, dict] = {}
        self.balances: dict[str, int] = {}
        self.ibans: dict[str, tuple[str, str]] = {}  # customer -> (country, iban)
        self.idempotent: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self._n = itertools.count(1)
        self._lock = threading.Lock()
        self.clock = int(time.time())

    def tick(self) -> int:
        """Strictly increasing `created` timestamps, so newest-first order is well defined."""
        self.clock += 1
        return self.clock

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # dispatch ------------------------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            method, path = request.method, request.url.path
            self.calls.append((method, path))
            if not request.headers.get("Authorization", "").startswith("Bearer "):
                return _err(401, "invalid_request_error", "You did not provide an API key.")
            pairs = parse_qsl(request.url.query.decode()) if method == "GET" else parse_qsl(request.content.decode())
            params = unflatten(pairs)
            idem = request.headers.get("Idempotency-Key")
            if idem and (method, path, idem) in self._idem_keys():
                return httpx.Response(200, json=self.idempotent[f"{method} {path} {idem}"])
            try:
                body = self._route(method, path.strip("/").split("/"), params)
            except _StripeErr as e:
                return _err(e.status, e.type, e.message, e.param, e.code)
            if idem:
                self.idempotent[f"{method} {path} {idem}"] = body
            return httpx.Response(200, json=body)

    def _idem_keys(self):
        return {tuple(k.split(" ", 2)) for k in self.idempotent}

    def _route(self, method: str, p: list[str], q: dict) -> dict:
        match (method, p):
            case ("GET", ["v1", "customers", "search"]):
                return self._search_customers(q)
            case ("GET", ["v1", "payment_intents"]):
                return self._list_intents(q)
            case ("GET", ["v1", "payment_intents", "search"]):
                return self._search(q, [_intent_public(pi) for pi in self.intents.values()], "/v1/payment_intents/search")
            case ("POST", ["v1", "payment_intents", pid]):
                self._intent(pid)
                self.intents[pid]["metadata"].update(q.get("metadata") or {})
                return _intent_public(self.intents[pid])
            case ("GET", ["v1", "customers"]):
                email = q.get("email")
                data = [c for c in self.customers.values() if email is None or c["email"] == email]
                return {"object": "list", "url": "/v1/customers", "has_more": False, "data": data[: int(q.get("limit", 10))]}
            case ("POST", ["v1", "customers"]):
                return self._create_customer(q)
            case ("POST", ["v1", "customers", cid]):
                c = self._customer(cid)
                mode = ((q.get("cash_balance") or {}).get("settings") or {}).get("reconciliation_mode")
                if mode:
                    c["_reconciliation"] = mode
                c["metadata"].update(q.get("metadata") or {})
                return _public(c)
            case ("POST", ["v1", "customers", cid, "funding_instructions"]):
                return self._funding_instructions(cid, q)
            case ("POST", ["v1", "payment_intents"]):
                return self._create_intent(q)
            case ("GET", ["v1", "payment_intents", pid]):
                return self._intent(pid)
            case ("POST", ["v1", "payment_intents", pid, "apply_customer_balance"]):
                return self._apply(pid, q)
            case ("POST", ["v1", "test_helpers", "customers", cid, "fund_cash_balance"]):
                return self._fund(cid, q)
        raise _StripeErr(404, "invalid_request_error", f"Unrecognized request URL ({method}: /{'/'.join(p)}).")

    # customers -----------------------------------------------------------------------------------

    def _create_customer(self, q: dict) -> dict:
        cid = "cus_" + _rand(14)
        mode = ((q.get("cash_balance") or {}).get("settings") or {}).get("reconciliation_mode") or "automatic"
        c = {"id": cid, "object": "customer", "name": q.get("name"), "email": q.get("email"),
             "metadata": dict(q.get("metadata") or {}), "livemode": False, "created": self.tick(),
             "_reconciliation": mode}
        self.customers[cid] = c
        self.balances[cid] = 0
        return _public(c)

    def _customer(self, cid: str) -> dict:
        if cid not in self.customers:
            raise _StripeErr(404, "invalid_request_error", f"No such customer: '{cid}'", "customer", "resource_missing")
        return self.customers[cid]

    def _address(self, cid: str, country: str) -> dict:
        if country not in EU_COUNTRIES:
            raise _StripeErr(400, "invalid_request_error",
                             f"The country provided ({country}) is not supported for `eu_bank_transfer` details. "
                             "`eu_bank_transfer` details can be provided with the following countries: DE, FR, IE, or NL.",
                             "bank_transfer[eu_bank_transfer][country]")
        if cid not in self.ibans:
            n = next(self._n)
            bban = {"IE": f"IRBB931758{n:08d}", "DE": f"{n:018d}", "FR": f"{n:023d}", "NL": f"CITI{n:010d}"}[country]
            self.ibans[cid] = (country, make_iban(country, bban))
        _, iban = self.ibans[cid]
        holder = self.account_holder or str(self.customers[cid].get("name") or "").split(" · ")[0]
        return {"iban": {"account_holder_name": holder, "bic": _BIC[country], "country": country,
                         "iban": iban}, "supported_networks": ["sepa"], "type": "iban"}

    def _funding_instructions(self, cid: str, q: dict) -> dict:
        self._customer(cid)
        bt = q.get("bank_transfer") or {}
        if q.get("funding_type") != "bank_transfer" or bt.get("type") != "eu_bank_transfer" or q.get("currency") != "eur":
            raise _StripeErr(400, "invalid_request_error", "Invalid funding instructions request.", "bank_transfer")
        country = (bt.get("eu_bank_transfer") or {}).get("country", "")
        return {"object": "funding_instructions",
                "bank_transfer": {"country": country, "financial_addresses": [self._address(cid, country)],
                                  "type": "eu_bank_transfer"},
                "currency": "eur", "funding_type": "bank_transfer", "livemode": False}

    # payment intents -----------------------------------------------------------------------------

    def _create_intent(self, q: dict) -> dict:
        cid = q.get("customer")
        if not cid:
            raise _StripeErr(400, "invalid_request_error",
                             "Bank transfers aren't available on PaymentIntents without a customer.", "customer")
        self._customer(cid)
        if q.get("allowed_payment_method_types") != ["customer_balance"] or (q.get("payment_method_data") or {}).get("type") != "customer_balance":
            raise _StripeErr(400, "invalid_request_error", "Leash's fake only knows customer_balance PaymentIntents.",
                             "allowed_payment_method_types")
        cb = ((q.get("payment_method_options") or {}).get("customer_balance") or {})
        bt = cb.get("bank_transfer") or {}
        if cb.get("funding_type") != "bank_transfer" or bt.get("type") != "eu_bank_transfer":
            raise _StripeErr(400, "invalid_request_error", "funding_type bank_transfer with eu_bank_transfer is required.",
                             "payment_method_options[customer_balance]")
        country = (bt.get("eu_bank_transfer") or {}).get("country", "")
        address = self._address(cid, country)
        amount = int(q["amount"])
        if amount < 50:
            raise _StripeErr(400, "invalid_request_error", "Amount must be at least €0.50 eur", "amount", "amount_too_small")
        pid = "pi_" + _rand(24)
        pi = {"id": pid, "object": "payment_intent", "amount": amount, "amount_received": 0, "currency": "eur",
              "customer": cid, "description": q.get("description"), "metadata": dict(q.get("metadata") or {}),
              "livemode": False, "created": self.tick(), "payment_method_types": ["customer_balance"],
              "status": "requires_action",
              "_remaining": amount, "_reference": _rand(12, string.ascii_uppercase + string.digits),
              "_address": address}
        self.intents[pid] = pi
        if self.customers[cid]["_reconciliation"] == "automatic" and self.balances[cid] >= amount:
            self._move(pi, amount)
        return _intent_public(pi)

    def _intent(self, pid: str) -> dict:
        if pid not in self.intents:
            raise _StripeErr(404, "invalid_request_error", f"No such payment_intent: '{pid}'", "intent", "resource_missing")
        return _intent_public(self.intents[pid])

    def _move(self, pi: dict, amount: int) -> None:
        self.balances[pi["customer"]] -= amount
        pi["_remaining"] -= amount
        pi["amount_received"] += amount
        if pi["_remaining"] == 0:
            pi["status"] = "succeeded"

    def _apply(self, pid: str, q: dict) -> dict:
        self._intent(pid)
        pi = self.intents[pid]
        if pi["status"] != "requires_action":
            raise _StripeErr(400, "invalid_request_error",
                             f"This PaymentIntent's status is {pi['status']}; it cannot be funded.", None,
                             "payment_intent_unexpected_state")
        amount = int(q.get("amount") or pi["_remaining"])
        amount = min(amount, pi["_remaining"])
        if self.balances[pi["customer"]] < amount:
            raise _StripeErr(400, "invalid_request_error", "The customer's cash balance is too low.", "amount",
                             "insufficient_cash_balance")
        self._move(pi, amount)
        return _intent_public(pi)

    def _fund(self, cid: str, q: dict) -> dict:
        c = self._customer(cid)
        amount = int(q["amount"])
        self.balances[cid] += amount
        reference = q.get("reference") or ""
        if c["_reconciliation"] == "automatic":
            match = [p for p in self.intents.values() if p["customer"] == cid and p["status"] == "requires_action"
                     and p["_reference"] == reference]
            for p in match[:1]:
                self._move(p, min(p["_remaining"], self.balances[cid]))
        return {"id": "ccsbtxn_" + _rand(24), "object": "customer_cash_balance_transaction", "currency": "eur",
                "customer": cid, "ending_balance": self.balances[cid], "livemode": False, "net_amount": amount,
                "type": "funded", "funded": {"bank_transfer": {"reference": reference, "type": "eu_bank_transfer"}}}

    # reads for the merchant review ------------------------------------------------------------------

    def _list_intents(self, q: dict) -> dict:
        limit = int(q.get("limit", 10))
        if not 1 <= limit <= 100:
            raise _StripeErr(400, "invalid_request_error", "Invalid integer: limit must be between 1 and 100.", "limit")
        rows = [pi for pi in self.intents.values() if not q.get("customer") or pi["customer"] == q["customer"]]
        rows.sort(key=lambda pi: pi["created"], reverse=True)
        after = q.get("starting_after")
        if after:
            ids = [pi["id"] for pi in rows]
            if after not in ids:
                raise _StripeErr(404, "invalid_request_error", f"No such payment_intent: '{after}'", "starting_after")
            rows = rows[ids.index(after) + 1:]
        return {"object": "list", "url": "/v1/payment_intents", "has_more": len(rows) > limit,
                "data": [_intent_public(pi) for pi in rows[:limit]]}

    def _search_customers(self, q: dict) -> dict:
        return self._search(q, [_public(c) for c in self.customers.values()], "/v1/customers/search")

    def _search(self, q: dict, objects: list[dict], url: str) -> dict:
        query = (q.get("query") or "").strip()
        if not query:
            raise _StripeErr(400, "invalid_request_error", "Missing required param: query.", "query")
        has_and, has_or = re.search(r"\s(?:AND|and)\s", query), re.search(r"\s(?:OR|or)\s", query)
        if has_and and has_or:
            raise _StripeErr(400, "invalid_request_error", "You can't combine AND and OR in the same query.", "query")
        parts = [c for c in re.split(r"\s+(?:AND|and|OR|or)\s+", query) if c.strip()]
        if len(parts) > 10:
            raise _StripeErr(400, "invalid_request_error", "A query can have at most 10 clauses.", "query")
        tests = [_clause(c.strip()) for c in parts]
        combine = any if has_or else all
        data = [o for o in objects if combine(t(o) for t in tests)]
        data.sort(key=lambda o: o.get("created", 0), reverse=True)
        limit = int(q.get("limit", 10))
        start = int(q.get("page") or 0)
        more = len(data) > start + limit
        return {"object": "search_result", "url": url, "has_more": more,
                "next_page": str(start + limit) if more else None, "data": data[start:start + limit]}

    # test helpers ----------------------------------------------------------------------------------

    def set_payee_iban(self, pid: str, iban: str) -> None:
        """Model a past payment recorded with another IBAN (history.py's CHANGED case)."""
        self.intents[pid]["metadata"]["leash_payee_iban"] = iban


_CLAUSE = re.compile(r"""^(-?)(metadata\[['"]([^'"]+)['"]\]|[a-z_]+)\s*(:|~)\s*(?:'([^']*)'|"([^"]*)"|(\S+))$""")


def _clause(clause: str):
    """One search clause as a predicate on a customer or a PaymentIntent."""
    m = _CLAUSE.match(clause)
    if not m:
        raise _StripeErr(400, "invalid_request_error", f"Invalid search query: {clause}", "query")
    neg, field, meta_key, op = m.group(1), m.group(2), m.group(3), m.group(4)
    value = next(v for v in (m.group(5), m.group(6), m.group(7)) if v is not None).lower()
    if op == "~" and len(value) < 3:
        raise _StripeErr(400, "invalid_request_error", "Substrings must be at least 3 characters.", "query")

    def test(c: dict) -> bool:
        have = str((c.get("metadata") or {}).get(meta_key) if meta_key else c.get(field) or "").lower()
        if op == "~":
            hit = value in have
        elif meta_key:
            hit = have == value  # metadata is a token: exact, case-insensitive
        else:
            hit = " ".join(value.split()) in " ".join(have.split())  # a string: all the words, in order
        return hit != bool(neg)

    return test


class _StripeErr(Exception):
    def __init__(self, status: int, type_: str, message: str, param: str | None = None, code: str | None = None):
        super().__init__(message)
        self.status, self.type, self.message, self.param, self.code = status, type_, message, param, code


def _err(status: int, type_: str, message: str, param: str | None = None, code: str | None = None) -> httpx.Response:
    e = {"type": type_, "message": message}
    if param:
        e["param"] = param
    if code:
        e["code"] = code
    return httpx.Response(status, content=json.dumps({"error": e}).encode(), headers={"Content-Type": "application/json"})


def _public(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if not k.startswith("_")}


def _intent_public(pi: dict) -> dict:
    out = _public(pi)
    if pi["status"] == "requires_action":
        out["next_action"] = {"type": "display_bank_transfer_instructions", "display_bank_transfer_instructions": {
            "amount_remaining": pi["_remaining"], "currency": "eur", "financial_addresses": [pi["_address"]],
            "hosted_instructions_url": None, "reference": pi["_reference"], "type": "eu_bank_transfer"}}
    else:
        out["next_action"] = None
    return out


def _rand(n: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(n))
