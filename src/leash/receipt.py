"""Hash-chained audit trail: every event commits to the one before it.

The chain alone only shows the events are consistent: anyone could recompute it after editing an event.
So the head and the event count are also signed with a server-held key (HMAC-SHA256), and each event is
appended to a file as it happens. A receipt is checked against its signature: an edited, reordered or
truncated log no longer matches. The key is LEASH_RECEIPT_KEY, or a random key kept in
data/.receipt_key (never committed). In production the signature would be anchored outside the server
too (for example in the bank's transaction description)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from leash.models import Event

GENESIS = "0" * 64


def _digest(prev_hash: str, seq: int, at: str, kind: str, data: dict[str, Any]) -> str:
    body = json.dumps({"prev": prev_hash, "seq": seq, "at": at, "kind": kind, "data": data},
                      sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _key() -> bytes:
    env = os.getenv("LEASH_RECEIPT_KEY")
    if env:
        return env.encode()
    from leash.registry import DATA

    f = DATA / ".receipt_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip().encode()


def sign(head: str, count: int, key: bytes | None = None) -> str:
    return hmac.new(key or _key(), f"{count}:{head}".encode(), hashlib.sha256).hexdigest()


class AuditLog:
    def __init__(self, path: Path | None = None, key: bytes | None = None) -> None:
        self.events: list[Event] = []
        self.path = path
        self._key = key

    def append(self, kind: str, **data: Any) -> Event:
        prev = self.events[-1].hash if self.events else GENESIS
        ev = Event(seq=len(self.events), kind=kind, data=data, prev_hash=prev)
        ev.hash = _digest(prev, ev.seq, ev.at.isoformat(), kind, ev.model_dump(mode="json")["data"])
        self.events.append(ev)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(ev.model_dump_json() + "\n")
        return ev

    @property
    def signature(self) -> str:
        return sign(self.head, len(self.events), self._key)

    def verify_signature(self, signature: str) -> bool:
        """The chain is intact AND matches a signature issued earlier for this exact length and head."""
        return self.verify() and hmac.compare_digest(signature, self.signature)

    @property
    def head(self) -> str:
        return self.events[-1].hash if self.events else GENESIS

    def verify(self) -> bool:
        prev = GENESIS
        for i, ev in enumerate(self.events):
            data = ev.model_dump(mode="json")["data"]
            if ev.seq != i or ev.prev_hash != prev or ev.hash != _digest(prev, ev.seq, ev.at.isoformat(), ev.kind, data):
                return False
            prev = ev.hash
        return True
