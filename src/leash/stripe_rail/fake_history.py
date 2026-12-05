"""The in-memory Stripe (fake.py) plus the reads the trust layer needs (history.py, resolve.py).

Adds, with live Stripe's shapes (checked against docs.stripe.com and live test mode, 2026-12-05):
- `created` (Unix seconds) on customers and PaymentIntents, from a clock tests can set;
- `GET /v1/payment_intents?customer=..&limit=..&starting_after=..`: newest first, `has_more`;
- `GET /v1/customers/search?query=..`: Stripe's query language for the clauses Leash uses
  (`field:"v"`, `field~"v"` with the 3-character minimum, `metadata['k']:'v'`, AND or OR but not both);
- `POST /v1/payment_intents/{id}` with `metadata[...]` (metadata update).
Test helper: `set_payee_iban(pi, iban)` to model a past payment that went to another IBAN.
"""

from __future__ import annotations

import re
import time
from typing import Any

from leash.stripe_rail.fake import FakeStripe, _intent_public, _public, _StripeErr

_CLAUSE = re.compile(r"""^(-?)(metadata\[['"]([^'"]+)['"]\]|[a-z_]+)\s*(:|~)\s*(?:'([^']*)'|"([^"]*)"|(\S+))$""")


class HistoryFakeStripe(FakeStripe):
    def __init__(self, account_holder: str | None = None) -> None:
        super().__init__(account_holder)
        self.clock = int(time.time())

    def tick(self) -> int:
        """Strictly increasing timestamps, so newest-first order is well defined."""
        self.clock += 1
        return self.clock

    def _route(self, method: str, p: list[str], q: dict) -> dict:
        match (method, p):
            case ("GET", ["v1", "payment_intents"]):
                return self._list_intents(q)
            case ("GET", ["v1", "customers", "search"]):
                return self._search_customers(q)
            case ("POST", ["v1", "payment_intents", pid]):
                self._intent(pid)
                self.intents[pid]["metadata"].update(q.get("metadata") or {})
                return _intent_public(self.intents[pid])
        return super()._route(method, p, q)

    def _create_customer(self, q: dict) -> dict:
        out = super()._create_customer(q)
        self.customers[out["id"]]["created"] = self.tick()
        return _public(self.customers[out["id"]])

    def _create_intent(self, q: dict) -> dict:
        out = super()._create_intent(q)
        self.intents[out["id"]]["created"] = self.tick()
        return _intent_public(self.intents[out["id"]])

    # reads -----------------------------------------------------------------------------------------

    def _list_intents(self, q: dict) -> dict:
        limit = int(q.get("limit", 10))
        if not 1 <= limit <= 100:
            raise _StripeErr(400, "invalid_request_error", "Invalid integer: limit must be between 1 and 100.", "limit")
        rows = [pi for pi in self.intents.values() if not q.get("customer") or pi["customer"] == q["customer"]]
        rows.sort(key=lambda pi: pi.get("created", 0), reverse=True)
        after = q.get("starting_after")
        if after:
            ids = [pi["id"] for pi in rows]
            if after not in ids:
                raise _StripeErr(404, "invalid_request_error", f"No such payment_intent: '{after}'", "starting_after")
            rows = rows[ids.index(after) + 1:]
        page = rows[:limit]
        return {"object": "list", "url": "/v1/payment_intents", "has_more": len(rows) > limit,
                "data": [_intent_public(pi) for pi in page]}

    def _search_customers(self, q: dict) -> dict:
        query = (q.get("query") or "").strip()
        if not query:
            raise _StripeErr(400, "invalid_request_error", "Missing required param: query.", "query")
        has_and = re.search(r"\s(AND|and)\s", query)
        has_or = re.search(r"\s(OR|or)\s", query)
        if has_and and has_or:
            raise _StripeErr(400, "invalid_request_error", "You can't combine AND and OR in the same query.", "query")
        parts = [c.strip() for c in re.split(r"\s+(?:AND|and|OR|or)\s+", query) if c.strip()]
        if len(parts) > 10:
            raise _StripeErr(400, "invalid_request_error", "A query can have at most 10 clauses.", "query")
        tests = [self._clause(c) for c in parts]
        combine = any if has_or else all
        data = [_public(c) for c in self.customers.values() if combine(t(c) for t in tests)]
        limit = int(q.get("limit", 10))
        return {"object": "search_result", "url": "/v1/customers/search", "has_more": len(data) > limit,
                "next_page": None, "data": data[:limit]}

    def _clause(self, clause: str):
        m = _CLAUSE.match(clause)
        if not m:
            raise _StripeErr(400, "invalid_request_error", f"Invalid search query: {clause}", "query")
        neg, field, meta_key, op = m.group(1), m.group(2), m.group(3), m.group(4)
        value = next(v for v in (m.group(5), m.group(6), m.group(7)) if v is not None).lower()
        if op == "~" and len(value) < 3:
            raise _StripeErr(400, "invalid_request_error", "Substrings must be at least 3 characters.", "query")

        def get(c: dict) -> str:
            if meta_key:
                return str((c.get("metadata") or {}).get(meta_key) or "")
            return str(c.get(field) or "")

        def test(c: dict) -> bool:
            have = get(c).lower()
            hit = value in have if op == "~" else (have == value if meta_key else " ".join(value.split()) in have)
            return not hit if neg else hit

        return test

    # test helpers ----------------------------------------------------------------------------------

    def set_payee_iban(self, pid: str, iban: str) -> None:
        self.intents[pid]["metadata"]["leash_payee_iban"] = iban
