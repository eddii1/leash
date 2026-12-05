"""Compile the user's sentence into a mandate.

Isolation: this step sees only the sentence and the trusted merchant directory. It runs before the agent
opens any page, so a poisoned page cannot reach it. Two independent readings must agree on the money:
the model's reading and a deterministic parse of the sentence. If they disagree, the stricter one wins
and the user sees it before approving.

Rules (the sentence sets each ceiling, the model can only go lower): the smallest euro amount caps the total,
or each payment when the sentence says "each" over a stated number of payments (total = cap x count unless a
total is stated); "1.500"-style amounts are refused as ambiguous. Payments are 1 and expiry 30 minutes unless
stated. Payees are the shops the sentence names, or at most one the model infers by category.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from leash import llm, registry
from leash.models import Mandate, Payee, now

SYSTEM = """You turn one shopping instruction into a payment mandate. Output only JSON.
You know only the user's sentence and this directory of merchants the user's bank has verified.
Never invent merchants. If the sentence names no merchant from the directory, use the closest by category only if it is unambiguous, else return {"error": "..."}.
Schema:
{"merchant_slugs": [slug], "items": ["short plain description of what to buy"], "max_per_payment": number, "max_total": number, "max_payments": integer, "expires_in_minutes": integer}
Rules: the cap is the euro amount the user said ("up to 15", "under 30", "max 20 euros"). If no amount is stated return {"error": "Please say how much you allow."}. max_total equals the cap unless the user explicitly allows more in total; if the user says the amount is per payment ("5 euros each, three payments"), max_per_payment is that amount and max_total is that amount times the payments unless a total is stated. max_payments is 1 unless the user explicitly asks for several payments. expires_in_minutes is 30 unless stated."""

_CUE = r"(?:\b(?:up to|under|max(?:imum)?|at most|no more than|less than|budget(?: of)?)\b|≤|<=)"
_NUM = r"(\d+(?:[.,]\d+)*)"  # greedy on purpose: "1.500" is read whole, then refused as ambiguous
_AMOUNT = re.compile(rf"{_CUE}\s*€?\s*{_NUM}|€\s*{_NUM}|(?<![\d.,]){_NUM}\s*(?:€|eur(?:os?)?\b)", re.IGNORECASE)
_THOUSANDS = re.compile(r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?")
_PLAIN = re.compile(r"\d+(?:[.,]\d{1,2})?")
_TOTAL_BEFORE = re.compile(r"(?:\bin\s+total|\btotal(?:\s+of)?)\s*:?\s*$", re.IGNORECASE)
_TOTAL_AFTER = re.compile(r"\s*(?:€|eur(?:os?)?\b)?\s*(?:in\s+total|total|overall|altogether)\b", re.IGNORECASE)
_EACH = re.compile(r"\b(?:each|apiece|per\s+(?:payment|transfer|instal{1,2}ment)|an?\s+(?:payment|transfer))\b", re.IGNORECASE)
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_N = r"(?<![\w.,])(\d+|one|two|three|four|five)"
_COUNT = re.compile(rf"{_N}\s+(?:separate\s+)?(?:payments?|transfers?|instal{{1,2}}ments?|times)\b", re.IGNORECASE)
_DURATION = re.compile(rf"{_N}\s*(minutes?|mins?|hours?|h)\b", re.IGNORECASE)

MAX_PAYMENTS = 5
MIN_MINUTES, MAX_MINUTES, DEFAULT_MINUTES = 5, 24 * 60, 30


class CompileError(ValueError):
    pass


def _amounts(sentence: str) -> list[tuple[Decimal, bool]]:
    """Every euro amount in the sentence, with whether it is marked as a total ("12 euros in total")."""
    found = []
    for m in _AMOUNT.finditer(sentence):
        raw = next(g for g in m.groups() if g)
        if _THOUSANDS.fullmatch(raw):
            raise CompileError(f'"{raw}" could mean two different amounts. Please write it without a thousands '
                               'separator, for example "1500" or "12.50".')
        if not _PLAIN.fullmatch(raw):
            raise CompileError(f'I cannot read the amount "{raw}". Please write it like "15" or "12.50".')
        is_total = bool(_TOTAL_BEFORE.search(sentence[: m.start()]) or _TOTAL_AFTER.match(sentence, m.end()))
        found.append((Decimal(raw.replace(",", ".")), is_total))
    return found


def parse_cap(sentence: str) -> Decimal | None:
    """The strictest (smallest) euro amount in the sentence, or None if it states none."""
    amounts = _amounts(sentence)
    return min(a for a, _ in amounts) if amounts else None


def _stated(pattern: re.Pattern, sentence: str, unit_minutes: bool = False) -> int | None:
    """The smallest count (or duration in minutes) the sentence states, or None."""
    values = []
    for m in pattern.finditer(sentence):
        n = int(_WORDS.get(m.group(1).lower(), m.group(1)))
        values.append(n * 60 if unit_minutes and m.group(2).lower().startswith("h") else n)
    return min(values) if values else None


def _named_slugs(sentence: str) -> list[str]:
    """Directory merchants the sentence names, by name or by slug with dashes as spaces."""
    low = " ".join(sentence.lower().split())
    return [m.slug for m in registry.merchants().values() if m.name.lower() in low or m.slug.replace("-", " ") in low]


def _directory_prompt() -> str:
    return "\n".join(f"- {m.slug}: {m.name} ({m.category}, {m.domain})" for m in registry.merchants().values())


def compile_mandate(sentence: str, model: str | None = None) -> Mandate:
    sentence = sentence.strip()
    if not sentence:
        raise CompileError("Say what you want to buy.")
    _amounts(sentence)  # refuse an ambiguous amount ("1.500") before spending a model call
    prompt = f"Merchant directory:\n{_directory_prompt()}\n\nUser sentence: {sentence}"
    try:
        out = llm.complete_json(SYSTEM, prompt, model=model or llm.default_model("compiler"))
    except llm.LLMError:
        out = _fallback(sentence)
    if isinstance(out, dict) and "error" in out:
        raise CompileError(str(out["error"]))
    return build(sentence, out)


_UNREADABLE = "The compiler gave an unreadable mandate. Please try again."


def _model_number(out: dict, key: str) -> Decimal | None:
    """A finite, non-negative number from the model reply; None if absent. Anything else is a CompileError."""
    if key not in out:
        return None
    v = out[key]
    if isinstance(v, bool) or not isinstance(v, (int, float, str, Decimal)):
        raise CompileError(_UNREADABLE)
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation as e:
        raise CompileError(_UNREADABLE) from e
    if not d.is_finite() or d < 0:
        raise CompileError(_UNREADABLE)
    return d


def _model_int(out: dict, key: str) -> int | None:
    d = _model_number(out, key)
    if d is None:
        return None
    if d != d.to_integral_value():
        raise CompileError(_UNREADABLE)
    return int(d)


def _clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(n, hi))


def _merchants(sentence: str, out: dict) -> list[str]:
    raw = out.get("merchant_slugs") or []
    if not isinstance(raw, list):
        raise CompileError(_UNREADABLE)
    model = list(dict.fromkeys(s for s in raw if isinstance(s, str) and registry.by_slug(s)))
    named = _named_slugs(sentence)
    if named:
        # The user's own words bound the payees: the model may drop a named shop, never add one.
        slugs = [s for s in model if s in named]
    elif len(model) > 1:
        raise CompileError("More than one shop could match. Please name the shop.")
    else:
        slugs = model  # no shop named: at most one, inferred by category
    if not slugs:
        raise CompileError("I could not match a merchant your bank knows.")
    return slugs


def build(sentence: str, out: dict) -> Mandate:
    if not isinstance(out, dict):
        raise CompileError(_UNREADABLE)
    slugs = _merchants(sentence, out)
    amounts = _amounts(sentence)
    if not amounts:
        raise CompileError("Please say how much you allow.")

    # Counts and durations come from the sentence; the model may only lower them.
    model_payments = _model_int(out, "max_payments")
    model_minutes = _model_int(out, "expires_in_minutes")
    stated_payments = _stated(_COUNT, sentence)
    stated_minutes = _stated(_DURATION, sentence, unit_minutes=True)
    if stated_payments is None:
        max_payments = 1
    else:
        asked = stated_payments if model_payments is None else min(model_payments, stated_payments)
        max_payments = _clamp(asked, 1, MAX_PAYMENTS)
    if stated_minutes is None:
        minutes = DEFAULT_MINUTES
    else:
        asked = stated_minutes if model_minutes is None else min(model_minutes, stated_minutes)
        minutes = _clamp(asked, MIN_MINUTES, MAX_MINUTES)

    # The deterministic reading is the ceiling: the model can only make the mandate stricter.
    caps = [a for a, is_total in amounts if not is_total]
    totals = [a for a, is_total in amounts if is_total]
    if stated_payments is not None and stated_payments > 1 and _EACH.search(sentence):
        per_ceiling = min(caps or totals)  # "5 euros each, three payments": the cap is per payment
        total_ceiling = min(totals) if totals else per_ceiling * max_payments
    else:
        per_ceiling = total_ceiling = min(a for a, _ in amounts)  # the strictest amount caps the total
    model_per = _model_number(out, "max_per_payment")
    model_total = _model_number(out, "max_total")
    per = per_ceiling if model_per is None else min(model_per, per_ceiling)
    total = total_ceiling if model_total is None else min(model_total, total_ceiling)
    total = min(total, per * max_payments)
    per = min(per, total)
    if per <= 0:
        raise CompileError("Please say how much you allow.")

    raw_items = out.get("items") or []
    if isinstance(raw_items, str):
        raw_items = [raw_items]
    if not isinstance(raw_items, list):
        raise CompileError(_UNREADABLE)
    items = [str(i) for i in raw_items]
    payees = [Payee(name=registry.by_slug(s).name, iban=registry.by_slug(s).iban) for s in slugs]
    names = " or ".join(p.name for p in payees)
    # Plain words are generated from the enforced values, never taken from the model: what the user
    # reads is exactly what the guard and the bank enforce.
    plain = (
        f"Pay only {names}, at most €{per:,.2f}"
        + (f" per payment and €{total:,.2f} in total over {max_payments} payments" if max_payments > 1 else " in one payment")
        + (f", for {', '.join(items)}" if items else "")
        + f". Valid for {minutes} minutes."
    )
    return Mandate(
        id=f"m-{uuid.uuid4().hex[:8]}",
        sentence=sentence,
        merchant_slugs=slugs,
        payees=payees,
        items=items,
        max_per_payment=per,
        max_total=total,
        max_payments=max_payments,
        expires_at=now() + timedelta(minutes=minutes),
        plain_words=plain,
    )


def _fallback(sentence: str) -> dict:
    """Deterministic compile when no model is reachable: the merchants the sentence names, and no model
    limits, so build() takes every limit from the sentence alone."""
    slugs = _named_slugs(sentence)
    if not slugs:
        return {"error": "I could not match a merchant your bank knows."}
    return {"merchant_slugs": slugs, "items": [sentence.rstrip(" .")]}
