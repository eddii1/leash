"""Verify the merchants of a draft mandate at Stripe, before the user approves it (POST /api/mandate/{id}/verify).

The user names the merchant; the agent never chooses one. For each merchant of the draft mandate, in this
order (docs/stripe.md, "Merchant verification"):

1. Your history: the user's past payments to the merchant at Stripe (history.py): KNOWN, NEW or CHANGED.
   Read first, from the (user, merchant) Customer if it already exists; a missing Customer is "first time".
2. Stripe: the merchant's Customer and the IBAN of its EU bank-transfer funding instructions
   (`StripeRail.merchant_account(refresh=True)`). This IBAN becomes the mandate payee, so approval binds
   exactly what the user saw.
3. The merchant record: every succeeded payment to the merchant in this Stripe account, whoever paid
   (history.merchant_record). Labelled "demo account": the demo shops share one Stripe test account; in
   production this is the merchant's own Stripe account.

CHANGED (the IBAN Stripe gives differs from the IBAN of the user's last payment) sets `hold_reason`: no
approval without an explicit override. NEW needs one explicit confirmation. A name the directory does not
know is looked up among the user's merchants at Stripe (`lookup()`, candidates by name similarity); never
on the web.

Demo toggle: `simulate_changed` makes Leash pretend that Stripe now gives another IBAN (SIMULATED_IBAN) for
the merchant, to show the CHANGED hold. Labelled as a simulation in the response; the payee Leash would
bind stays the IBAN Stripe really gives.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from leash import registry
from leash.shops.catalog import make_iban
from leash.stripe_rail import calls, history
from leash.stripe_rail.api import DASHBOARD, StripeClient, StripeError

# What the CHANGED simulation pretends Stripe now gives: a valid-format Irish IBAN ending 9999, so the screen
# reads "IE..1174 -> IE..9999". Nobody owns it; it exists only in this demo toggle.
SIMULATED_IBAN = make_iban("IE", "IRBB93175800009999")
SIMULATION = "iban_changed"


def display_name(customer: Mapping[str, Any]) -> str:
    """The merchant's name on its Stripe Customer ("Bottega Rossi · Leash demo" -> "Bottega Rossi")."""
    slug = (customer.get("metadata") or {}).get("leash_merchant") or ""
    name = str(customer.get("name") or "").split(" · ")[0].strip()
    if name and not name.lower().startswith("leash "):
        return name
    m = registry.by_slug(slug)
    return m.name if m else (name or slug)


# ---------- names the sentence gives ------------------------------------------------------------------

_LEAD = re.compile(r"\b(?:from|at)\s+", re.IGNORECASE)
_CUT = re.compile(r"[,;:!?()\[\]\"€$£\d]|\.\s|\.$")
_STOP = {
    "up", "under", "for", "max", "maximum", "most", "least", "no", "less", "budget", "within", "in", "by", "and",
    "or", "with", "to", "pay", "paying", "euros", "euro", "eur", "each", "per", "today", "now", "please", "but",
    "only", "cost", "costing", "spend", "spending", "via", "using", "on", "if", "is", "it",
}
_GENERIC = {"the", "a", "an", "my", "our", "your", "usual", "same", "local", "shop", "store", "site", "website",
            "online", "one", "any", "some", "that", "this", "home", "once", "least"}


def named_phrases(sentence: str, known: Iterable[str] = ()) -> list[str]:
    """Shop names the sentence gives after "from" or "at" ("from Cartoleria Bianchi, up to 20 euros" ->
    ["Cartoleria Bianchi"]), minus the ones in `known` (directory names). Deterministic: the words after the
    cue, up to the first comma, amount or stop word, at most five words."""
    known_low = {k.lower() for k in known}
    out: list[str] = []
    for m in _LEAD.finditer(sentence):
        rest = sentence[m.end():]
        cut = _CUT.search(rest)
        picked: list[str] = []
        for w in (rest[: cut.start()] if cut else rest).split()[:6]:
            w = w.strip(".'’")
            if not w or w.lower() in _STOP:
                break
            picked.append(w)
        while picked and picked[0].lower() in {"the", "a", "an", "my", "our"}:
            picked.pop(0)
        picked = picked[:5]
        if not picked or all(w.lower() in _GENERIC for w in picked) or not any(len(w) >= 3 for w in picked):
            continue
        phrase = " ".join(picked)
        low = phrase.lower()
        if any(k in low or low in k for k in known_low):
            continue
        if low not in (p.lower() for p in out):
            out.append(phrase)
    return out


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", s.lower()) if len(w) >= 3]


def similarity(said: str, name: str) -> float:
    """How well `said` names `name`: whole-name similarity, or the best single-word match (a typo such as
    "Rosi" for "Rossi" still counts). Deterministic (difflib)."""
    a, b = " ".join(said.lower().split()), " ".join(name.lower().split())
    whole = difflib.SequenceMatcher(None, a, b).ratio()
    words = max((difflib.SequenceMatcher(None, x, y).ratio() for x in _words(said) for y in _words(name)), default=0.0)
    return max(whole, words)


MIN_SCORE = 0.8  # below this a Stripe merchant is not offered: "Rosi" ~ "Rossi" is 0.89, "Brera" ~ "Rossi" 0.2


# ---------- a name the directory does not know: the user's merchants at Stripe ------------------------

@dataclass(frozen=True)
class Candidate:
    slug: str
    name: str
    customer: str
    score: float  # 0..1, name similarity to what the user wrote
    in_directory: bool  # the demo has a shop for it

    def public(self, live: bool) -> dict[str, Any]:
        return {"slug": self.slug, "name": self.name, "customer": self.customer, "score": round(self.score, 2),
                "in_directory": self.in_directory,
                "dashboard_url": f"{DASHBOARD}/customers/{self.customer}" if live else None}


def user_merchants(client: StripeClient, user: str) -> list[dict[str, Any]]:
    """This user's merchant Customers at Stripe (metadata leash_user=<user>, leash_merchant set). Search
    first (Stripe's lookup by metadata); the list endpoint when search is unavailable."""
    try:
        data = client.request("GET", "/v1/customers/search",
                              {"query": f"metadata['leash_user']:'{user}'", "limit": 100}).get("data") or []
    except StripeError:
        data = client.request("GET", "/v1/customers", {"limit": 100}).get("data") or []
    return [c for c in data if (c.get("metadata") or {}).get("leash_user") == user
            and (c.get("metadata") or {}).get("leash_merchant")]


def search_candidates(client: StripeClient, phrase: str, user: str) -> list[Candidate]:
    """Stripe merchants whose name is close to what the user wrote, best first."""
    best: dict[str, Candidate] = {}
    for c in user_merchants(client, user):
        slug = c["metadata"]["leash_merchant"]
        name = display_name(c)
        score = similarity(phrase, name)
        if score >= MIN_SCORE and (slug not in best or score > best[slug].score):
            best[slug] = Candidate(slug=slug, name=name, customer=c["id"], score=score,
                                   in_directory=registry.by_slug(slug) is not None)
    return sorted(best.values(), key=lambda x: (-x.score, x.name))


def lookup(rail: Any, phrase: str) -> dict[str, Any]:
    """A merchant name the directory does not know, looked up at Stripe: candidates, or why not.
    The shape of one `merchants` entry of the verify response, with `slug` null and `candidates`."""
    item = _unresolved(phrase)
    with calls.recording(rail.mode) as made:
        item["stripe_calls"] = made
        with calls.step(f"Search your Stripe merchants for \"{phrase}\""):
            return _lookup(rail, phrase, item)


def _lookup(rail: Any, phrase: str, item: dict[str, Any]) -> dict[str, Any]:
    try:
        cands = search_candidates(rail.client, phrase, rail.user)
    except StripeError as e:
        item["hold_reason"] = (f"Leash could not look \"{phrase}\" up at Stripe ({e.message}). "
                               "Leash never looks merchants up on the web.")
        return item
    if not cands:
        item["hold_reason"] = (f"Stripe knows no merchant called \"{phrase}\" among the shops you pay through Stripe. "
                               "Leash never looks merchants up on the web, so this mandate cannot be approved.")
        return item
    names = " or ".join(c.name for c in cands[:3])
    item["candidates"] = [c.public(rail.live) for c in cands]
    item["hold_reason"] = (f"\"{phrase}\" is not a merchant Leash knows. At Stripe you pay {names}: did you mean "
                           f"{'one of them' if len(cands) > 1 else 'that'}? Name it to continue.")
    return item


def _unresolved(phrase: str) -> dict[str, Any]:
    return {"stripe_calls": [], "slug": None, "name": phrase, "named_as": phrase, "matched": None, "your_history": None, "stripe": None,
            "merchant_record": None, "needs_confirmation": False, "hold_reason": None, "candidates": [],
            "simulated": None}


# ---------- a directory merchant: history, Stripe, record ---------------------------------------------

# The plain step names of the Stripe calls behind verify and history (`stripe_calls[].step`).
PAST_STEP = "Read your past payments to it"
IBAN_STEP = "Ask Stripe for its bank account (IBAN)"
RECORD_STEP = "Read the merchant record"


def find_step(name: str) -> str:
    return f"Find {name} among your Stripe merchants"


def verify_merchant(rail: Any, slug: str, *, named_as: str | None = None, matched: str = "named",
                    simulate_changed: bool = False) -> dict[str, Any]:
    """One `merchants` entry of the verify response (docs/stripe.md). `rail` is a StripeRail.
    `matched`: "named" (the sentence names it), "chosen" (the user picked it from Stripe candidates) or
    "inferred" (the compiler matched it without the user naming it exactly: needs confirmation)."""
    m = registry.by_slug(slug)
    name = m.name if m else slug
    with calls.recording(rail.mode) as made:
        item = _verify(rail, slug, name, named_as=named_as, matched=matched, simulate_changed=simulate_changed)
    item["stripe_calls"] = made
    return item


def _verify(rail: Any, slug: str, name: str, *, named_as: str | None, matched: str,
            simulate_changed: bool) -> dict[str, Any]:
    item = _unresolved(named_as or name) | {"slug": slug, "name": name, "matched": matched}

    # 1. your history, before anything is created at Stripe
    try:
        with calls.step(find_step(name)):
            customer = rail.existing_customer(slug, refresh=True)
        with calls.step(PAST_STEP):
            payments = history.read_payments(rail.client, customer, merchant=slug) if customer else []
        read_error = None
    except StripeError as e:
        payments, read_error = [], str(e)

    # 2. Stripe: who to pay
    try:
        with calls.step(IBAN_STEP):
            acct = rail.merchant_account(slug, refresh=True)
    except StripeError as e:
        item["hold_reason"] = f"Stripe did not give {name}'s payment details ({e.message}). Leash will not guess a payee."
        return item
    shown = SIMULATED_IBAN if simulate_changed else acct.iban
    hist = history.assess(acct.name, shown, payments, error=read_error)
    item["your_history"] = hist.public() | {
        "history_url": f"/api/history/{slug}" + (f"?simulate={SIMULATION}" if simulate_changed else "")}
    item["stripe"] = {"customer": acct.customer, "iban": shown, "account_holder_name": acct.account_holder_name,
                      "bic": acct.bic, "dashboard_url": rail.url(acct.customer), "live": rail.live,
                      "summary": f"Stripe says {acct.name} is paid at {history.dots(shown)}."}
    if simulate_changed:
        item["simulated"] = {
            "kind": SIMULATION, "real_iban": acct.iban,
            "note": (f"Demo simulation: Stripe really gives {history.dots(acct.iban)}. Leash pretends it now gives "
                     f"{history.dots(shown)} to show a changed IBAN. Approved anyway, Leash binds the real one.")}
        if hist.tier != "CHANGED":
            item["simulated"]["note"] += (f" The hold shows only once a past payment to {acct.name} recorded its "
                                          "IBAN: make one paid run first.")

    # 3. the merchant's record at Stripe (all payers)
    with calls.step(RECORD_STEP):
        item["merchant_record"] = history.merchant_record(rail.client, slug, acct.name)

    item["hold_reason"] = hist.hold_reason
    item["needs_confirmation"] = hist.needs_confirmation or (matched == "inferred" and not hist.needs_override)
    if matched == "inferred":
        lead = (f"You wrote \"{named_as}\", not {acct.name}" if named_as and named_as != acct.name
                else f"You did not name a shop: Leash matched {acct.name} from your words")
        item["confirm_reason"] = f"{lead}. Confirm it is the shop you mean."
    elif hist.needs_confirmation:
        item["confirm_reason"] = f"New merchant for you: confirm {acct.name} once."
    return item


def can_approve(items: Iterable[Mapping[str, Any]]) -> bool:
    """Approvable without an override: every merchant resolved at Stripe and none on hold."""
    items = list(items)
    return bool(items) and all(it.get("slug") and it.get("stripe") and not it.get("hold_reason") for it in items)


def approval_errors(items: Iterable[Mapping[str, Any]], *, confirm_new: bool = False,
                    override_changed: bool = False) -> list[str]:
    """Why the mandate cannot be approved with these choices, one plain sentence each; empty when it can.
    An unresolved name or a Stripe error never passes; CHANGED needs `override_changed`; a merchant that
    needs confirmation (NEW, or not named exactly) needs `confirm_new`."""
    out = []
    for it in items:
        tier = (it.get("your_history") or {}).get("tier")
        if not it.get("slug") or not it.get("stripe"):
            out.append(it.get("hold_reason") or f"{it.get('name')} is not verified at Stripe.")
        elif tier == "CHANGED" and not override_changed:
            out.append(f"HOLD: {it.get('hold_reason')} Approve only with override_changed.")
        elif it.get("needs_confirmation") and not confirm_new and not (tier == "CHANGED" and override_changed):
            out.append(f"{it.get('confirm_reason') or 'Confirm the merchant.'} (confirm_new)")
    return out
