"""Credentials never leave Leash: not in the approval's bank binding, not in a payment trace, not in a log.

`scrub` drops every key that names a credential and replaces every known secret value (passwords, consumer
key, DirectLogin tokens, the Stripe key) and anything shaped like a Stripe key or a DirectLogin header."""

from __future__ import annotations

import re
from typing import Any

SECRET_KEYS = ("token", "password", "consumer_key", "directlogin", "authorization", "secret")
REDACTED = "[redacted]"
# Shapes that are a credential whatever their key: Stripe secret/restricted keys, a DirectLogin header value.
_SHAPES = re.compile(r"\b(?:sk|rk)_(?:test|live)_[A-Za-z0-9]+|DirectLogin\s+token=[^\s,\"']+", re.IGNORECASE)


def scrub(value: Any, secrets: tuple[str, ...] = ()) -> Any:
    """`value` (JSON-like) without credentials: keys that name one are dropped, and any known secret string
    (`secrets`: passwords, consumer key, tokens) is replaced wherever it appears."""
    if isinstance(value, dict):
        return {k: scrub(v, secrets) for k, v in value.items()
                if not any(s in str(k).lower().replace("-", "_") for s in SECRET_KEYS)}
    if isinstance(value, (list, tuple)):
        return [scrub(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret and len(secret) >= 4 and secret in value:
                value = value.replace(secret, REDACTED)
        return _SHAPES.sub(REDACTED, value)
    return value
