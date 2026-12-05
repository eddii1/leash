"""Who the user named, resolved at Stripe before approval, with the user's payment history attached.

The user names the merchant; the agent never chooses one. Before the mandate is shown for approval, Leash
resolves each merchant the sentence names at Stripe, server to server, and attaches the history tier
(history.py), so the approval card already says "Bottega Rossi - verified at Stripe - IBAN IE..1174 - you
paid them 3 times since 2 Dec".

- A merchant from the directory (data/merchants.json): its (user, merchant) Stripe Customer and the IBAN
  of its EU bank-transfer funding instructions (`StripeRail.merchant_account`, the same call approval
  uses, so approval binds exactly what the user reviewed).
- A merchant the sentence names that is NOT in the directory: looked up among this user's merchants at
  Stripe (`GET /v1/customers/search?query=metadata['leash_user']:'<user>'`, list as fallback), ranked by
  name similarity and returned as candidates. Never the web. No candidate: the mandate cannot be approved
  and says why. In production this lookup is Stripe's directory of connected accounts / Stripe profiles;
  the demo's merchants are Customers of one Stripe test account.
- A demo toggle (`simulate_changed`) makes Leash pretend that Stripe now gives a different IBAN for a
  merchant, to show the CHANGED hold. It is labelled as a simulation everywhere it shows.

`blockers()` is the approval rule: what still stops a mandate given the user's confirmations/overrides.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from leash import registry
from leash.shops.catalog import make_iban
from leash.stripe_rail import history
from leash.stripe_rail.api import DASHBOARD, StripeClient, StripeError

# The IBAN the CHANGED simulation pretends Stripe now gives: a valid-format Irish IBAN ending 9999, so the
# screen reads "IE..1174 -> IE..9999". Nobody owns it; it exists only in this demo toggle.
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


# ---------- merchants the sentence names but the directory does not know ----------------------------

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
    ["Cartoleria Bianchi"]), minus the ones in `known` (directory names, already resolved). Deterministic:
    the words after the cue, up to the first comma, amount or stop word, at most five words."""
    known_low = {k.lower() for k in known}
    out: list[str] = []
    for m in _LEAD.finditer(sentence):
        rest = sentence[m.end():]
        cut = _CUT.search(rest)
        words = (rest[: cut.start()] if cut else rest).split()
        picked: list[str] = []
        for w in words[:6]:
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


@dataclass(frozen=True)
class Candidate:
    slug: str
    name: str
    customer: str
    score: float  # 0..1, name similarity to what the user wrote
    in_directory: bool  # this demo has a shop for it

    def public(self, live: bool) -> dict[str, Any]:
        return {"slug": self.slug, "name": self.name, "customer": self.customer, "score": round(self.score, 2),
                "in_directory": self.in_directory,
                "dashboard_url": f"{DASHBOARD}/customers/{self.customer}" if live else None}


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


def user_merchants(client: StripeClient, user: str) -> list[dict[str, Any]]:
    """This user's merchant Customers at Stripe (metadata leash_user=<user>, leash_merchant set).
    Search first (Stripe's lookup by metadata); the list endpoint when search is unavailable."""
    try:
        res = client.request("GET", "/v1/customers/search",
                             {"query": f"metadata['leash_user']:'{user}'", "limit": 100})
        data = res.get("data") or []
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
        if score < MIN_SCORE:
            continue
        if slug not in best or score > best[slug].score:
            best[slug] = Candidate(slug=slug, name=name, customer=c["id"], score=score,
                                   in_directory=registry.by_slug(slug) is not None)
    return sorted(best.values(), key=lambda x: (-x.score, x.name))


# ---------- the review the approval card shows ------------------------------------------------------

def review_merchant(rail: Any, slug: str, *, simulate_changed: bool = False, said: str | None = None) -> dict[str, Any]:
    """A directory merchant resolved at Stripe, with its history tier. `rail` is a StripeRail.
    `said`: what the user wrote when the sentence did not name this merchant exactly (the compiler matched
    it, e.g. a typo): then the user confirms the merchant explicitly, whatever its history."""
    m = registry.by_slug(slug)
    name = m.name if m else slug
    try:
        acct = rail.merchant_account(slug)
    except StripeError as e:
        return _item(slug=slug, name=name, query=name, status="error",
                     reason=f"Stripe did not give {name}'s payment details ({e.message}). Leash will not guess a payee.")
    real_iban = acct.iban
    iban = SIMULATED_IBAN if simulate_changed else real_iban
    hist = history.check(rail.client, acct.customer, acct.name, iban, merchant=slug)
    stripe = {"customer": acct.customer, "iban": iban, "account_holder_name": acct.account_holder_name,
              "bic": acct.bic, "dashboard_url": rail.url(acct.customer), "live": rail.live}
    item = _item(slug=slug, name=acct.name, query=name, status="verified", stripe=stripe, history=hist.public(),
                 reason=hist.line)
    item["needs_confirmation"] = hist.needs_confirmation
    item["needs_override"] = hist.needs_override
    item["matched"] = "named" if said is None else "inferred"
    if said is not None and not hist.needs_override:
        item["needs_confirmation"] = True
        item["query"] = said
        item["reason"] = f"You wrote \"{said}\", not {acct.name}: confirm it is the shop you mean. {hist.line}"
    if simulate_changed:
        item["simulated"] = SIMULATION
        item["simulation_note"] = (f"Demo simulation: Stripe really gives {history.dots(real_iban)}. Leash pretends "
                                   f"it now gives {history.dots(iban)} to show what a changed IBAN looks like.")
        if hist.tier != "CHANGED":
            item["simulation_note"] += (f" It shows only once a past payment to {acct.name} recorded its IBAN: "
                                        "make one paid run first.")
    return item


def review_phrase(rail: Any, phrase: str) -> dict[str, Any]:
    """A merchant the user named that the directory does not know: candidates from Stripe, or why not."""
    try:
        cands = search_candidates(rail.client, phrase, rail.user)
    except StripeError as e:
        return _item(slug=None, name=phrase, query=phrase, status="error",
                     reason=f"Leash could not look \"{phrase}\" up at Stripe ({e.message}). Leash never looks merchants up on the web.")
    if not cands:
        return _item(slug=None, name=phrase, query=phrase, status="not_found",
                     reason=(f"Stripe knows no merchant called \"{phrase}\" among the shops you pay through Stripe. "
                             "Leash never looks merchants up on the web, so this mandate cannot be approved."))
    names = " or ".join(c.name for c in cands[:3])
    item = _item(slug=None, name=phrase, query=phrase, status="candidates",
                 reason=f"\"{phrase}\" is not a merchant Leash knows. At Stripe you pay {names}: did you mean "
                        f"{'one of them' if len(cands) > 1 else 'that'}?")
    item["candidates"] = [c.public(rail.live) for c in cands]
    return item


def review(rail: Any, slugs: Iterable[str], phrases: Iterable[str] = (), *,
           simulate_changed: Collection[str] = (), inferred: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The approval card's merchant list: resolved directory merchants, then unknown names.
    `inferred`: slug -> what the user wrote, for merchants the sentence does not name exactly."""
    inferred = inferred or {}
    out = [review_merchant(rail, s, simulate_changed=s in simulate_changed, said=inferred.get(s)) for s in slugs]
    out += [review_phrase(rail, p) for p in phrases]
    return out


def _item(*, slug: str | None, name: str, query: str, status: str, reason: str,
          stripe: dict[str, Any] | None = None, history: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"slug": slug, "name": name, "query": query, "status": status, "stripe": stripe, "history": history,
            "needs_confirmation": False, "needs_override": False, "candidates": [], "reason": reason,
            "simulated": None, "matched": None}


def blockers(items: Iterable[Mapping[str, Any]], confirmed: Collection[str] = (),
             overridden: Collection[str] = ()) -> list[str]:
    """Why the mandate cannot be approved yet, one plain sentence each; empty when it can.
    NEW needs the merchant in `confirmed`; CHANGED needs it in `overridden`; an unresolved name never passes."""
    out = []
    for it in items:
        slug, name = it.get("slug"), it.get("name")
        if it.get("status") != "verified" or not slug:
            out.append(it.get("reason") or f"{name} is not verified at Stripe.")
        elif it.get("needs_override") and slug not in overridden:
            out.append(f"HOLD: {it.get('reason')} Approve only with an explicit override.")
        elif it.get("needs_confirmation") and slug not in confirmed and slug not in overridden:
            out.append(f"Confirm {name} first: {it.get('reason')}")
    return out
