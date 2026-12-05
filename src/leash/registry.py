"""The trusted merchant directory: the bank's verified payees. Mandate payees come only from here."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from leash.models import Merchant

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


@lru_cache
def merchants() -> dict[str, Merchant]:
    raw = json.loads((DATA / "merchants.json").read_text())
    return {m["slug"]: Merchant(**m) for m in raw}


def by_slug(slug: str) -> Merchant | None:
    return merchants().get(slug)


def load(name: str) -> list[dict]:
    return json.loads((DATA / name).read_text())
