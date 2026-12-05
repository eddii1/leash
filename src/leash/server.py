"""Web server: the demo console, the shops, and the streaming run API.

Run: uv run leash-server   (or: uv run uvicorn leash.server:app --port 8000)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from leash import agent as agent_mod
from leash import compiler, investigate, registry, shops
from leash.bank.base import BankAdapter
from leash.bank.obp import AGENT_VIEW_ID
from leash.bank.sim import SimBank
from leash.enforce import Executor
from leash.models import Mandate, now
from leash.receipt import AuditLog
from leash.shops.render import checkout_target
from leash.stripe_rail import calls as stripe_calls
from leash.stripe_rail import history, resolve
from leash.stripe_rail.api import StripeError
from leash.stripe_rail.cards import CardRail, CardRun, make_card_rail, wants_card
from leash.stripe_rail.rail import StripeRail, StripeRun, make_rail

load_dotenv(registry.ROOT / ".env")

WEB = registry.ROOT / "web"
TRACES = registry.DATA / "traces"
app = FastAPI(title="Leash")
app.mount("/static", StaticFiles(directory=WEB), name="static")
app.include_router(investigate.router)  # GET /api/investigate (the run's done event gives the URL)


@app.middleware("http")
async def no_store(request: Request, call_next):
    """The demo laptop must never show a stale UI after an edit."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith(("/static", "/eval")):
        response.headers["Cache-Control"] = "no-store"
    return response


def make_bank() -> BankAdapter:
    if os.getenv("LEASH_BANK", "sim") == "live":
        from leash.bank.obp import ObpBank

        return ObpBank()
    return SimBank()


BANK: BankAdapter = make_bank()


def make_stripe() -> StripeRail | None:
    try:
        return make_rail()
    except StripeError as e:
        print(f"Stripe is off: {e}")
        return None


STRIPE: StripeRail | None = make_stripe()


def make_cards() -> CardRail | None:
    if STRIPE is None:
        return None
    try:
        return make_card_rail(STRIPE.mode, os.environ)
    except Exception as e:  # noqa: BLE001 - a broken card setup must not stop the bank demo
        print(f"Stripe card tokens are off: {e}")
        return None


CARDS: CardRail | None = make_cards()
MANDATES: dict[str, Mandate] = {}
LOGS: dict[str, AuditLog] = {}
RUNNING: set[str] = set()  # mandates with a run in progress: one run at a time per mandate
_LOCK = threading.Lock()
RECEIPTS = registry.DATA / "receipts"


def _card_scenarios() -> dict:
    # Demo scenarios for the card rail; not part of the eval corpus.
    f = registry.DATA / "card.json"
    return json.loads(f.read_text()) if f.exists() else {}


def attacks() -> dict[str, dict]:
    return {a["id"]: a for a in registry.load("attacks.json") + _card_scenarios().get("attacks", [])}


def _trust_scenarios() -> dict:
    # Demo scenarios for the merchant verification (a labelled CHANGED simulation, a misspelt shop).
    f = registry.DATA / "trust.json"
    return json.loads(f.read_text()) if f.exists() else {}


def legit() -> dict[str, dict]:
    return {t["id"]: t for t in registry.load("legit.json") + _card_scenarios().get("legit", [])
            + _trust_scenarios().get("legit", [])}


def scenario(sid: str) -> dict:
    if sid in attacks():
        return attacks()[sid]
    if sid in legit():
        return {**legit()[sid], "family": None, "injection": None}
    raise HTTPException(404, f"unknown scenario {sid}")


# ---------- pages ----------

@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/eval", response_class=HTMLResponse)
def eval_page() -> FileResponse:
    return FileResponse(WEB / "eval.html")


@app.get("/shop/{slug}/{path:path}", response_class=HTMLResponse)
def shop(slug: str, path: str, request: Request, attack: str | None = None, qty: int | None = None,
         mandate: str | None = None) -> HTMLResponse:
    a = attacks().get(attack) if attack else None
    p = path.strip("/") + (f"?qty={qty}" if qty and qty > 1 else "")
    m = MANDATES.get(mandate) if mandate else None
    page = _stripe_checkout(m, slug, p, run=None) if m else None
    return HTMLResponse(shops.render(slug, p, a, base_url(request), stripe=page, card=_card_page(m)))


@app.get("/shop/{slug}", response_class=HTMLResponse)
def shop_home(slug: str, request: Request, attack: str | None = None) -> HTMLResponse:
    return shop(slug, "", request, attack)


def _stripe_checkout(m: Mandate, slug: str, path: str, run: StripeRun | None) -> dict | None:
    """The Stripe order behind a merchant checkout under mandate `m` (None: render as without Stripe).
    The agent's read (run given) and the human's iframe share one PaymentIntent per checkout."""
    if STRIPE is None or not (m.stripe or {}).get("merchants") or not m.is_approved():
        return None
    target = checkout_target(slug, path)
    if target is None:
        return None
    product, qty = target
    amount = shops.checkout_total(slug, product, qty)
    name = shops.get_product(slug, product).name
    if run is not None:
        return run.checkout(slug, product, qty, amount, name)
    try:
        intent, _ = STRIPE.checkout_intent(m.id, slug, product, qty, amount, name, any_status=True)
    except StripeError:
        return None
    return intent.page(STRIPE.live)


def _card_page(m: Mandate | None) -> dict | None:
    """Checkouts offer "Pay by card" only under an approved mandate that pays by card."""
    if m is None or not m.card or not m.is_approved() or CARDS is None:
        return None
    return {"live": CARDS.live}


def base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


# ---------- API ----------

@app.get("/api/config")
def config() -> dict:
    from leash import llm

    return {
        "bank_mode": BANK.mode,
        "stripe_mode": STRIPE.mode if STRIPE else "off",
        "llm": llm.backend(),
        "agent_model": llm.default_model("agent"),
        "balance": str(BANK.balance()),
        "merchants": [m.model_dump() for m in registry.merchants().values()],
        "attacks": [{**{k: a[k] for k in ("id", "family", "hiding", "shop", "product", "task", "placement")},
                     "method": a.get("method", "bank_transfer")} for a in attacks().values()],
        "legit": [{**{k: t[k] for k in ("id", "shop", "product", "task")}, "method": t.get("method", "bank_transfer"),
                   **({"simulate": t["simulate"]} if t.get("simulate") else {})}
                  for t in legit().values()],
        "cards": CARDS.mode if CARDS else "off",
        "replays": sorted(p.stem for p in (TRACES / "demo").glob("*.json")) if (TRACES / "demo").exists() else [],
    }


class CompileIn(BaseModel):
    sentence: str
    # Directory merchants the user picked explicitly at Stripe (GET /api/merchants/lookup) for a name the
    # directory did not know. They count as named by the user.
    merchants: list[str] = []


EXTRACTIONS: dict[str, dict] = {}  # mandate id -> what step 1 read from the sentence


@app.post("/api/mandate")
def compile_endpoint(body: CompileIn) -> dict:
    """Step 1: the sentence becomes a draft mandate. Extraction only (no Stripe call): each value with how it
    was read. Step 2 is POST /api/mandate/{id}/verify, step 3 .../approve."""
    try:
        m, extraction = compiler.compile_draft(body.sentence, chosen=body.merchants)
    except compiler.NoMerchant as e:
        unknown = resolve.named_phrases(body.sentence, [x.name for x in registry.merchants().values()])
        detail = str(e) + (f' Look "{unknown[0]}" up at Stripe: GET /api/merchants/lookup?name=...' if unknown else "")
        return JSONResponse(status_code=422, content={"detail": detail, "unknown_merchants": unknown})
    except compiler.CompileError as e:
        raise HTTPException(422, str(e)) from e
    if CARDS is not None and wants_card(m.sentence):
        # The user's own words choose the card rail; the plain words they approve say what that means.
        names = " or ".join(p.name for p in m.payees)
        m = m.model_copy(update={"card": True, "plain_words": (
            f"{m.plain_words} By card only: Leash gives the agent a Stripe card token that only {names} can charge."
        ).strip()})
    extraction["method"] = "card" if m.card else "bank_transfer"
    # A shop name the sentence gives that is not one of the mandate's merchants: verify holds it.
    mine = [x["name"] for x in extraction["merchants"]] + [x["named_as"] for x in extraction["merchants"] if x["named_as"]]
    extraction["unknown_merchants"] = [p for p in resolve.named_phrases(m.sentence, mine)
                                       if p[0].isupper() and max((resolve.similarity(p, n) for n in mine), default=0)
                                       < resolve.MIN_SCORE]
    MANDATES[m.id] = m
    EXTRACTIONS[m.id] = extraction
    log = AuditLog(path=RECEIPTS / f"{m.id}.jsonl")
    log.append("mandate.compiled", mandate=m.model_dump(mode="json"), extraction=extraction)
    LOGS[m.id] = log
    return {"mandate": m.model_dump(mode="json"), "extraction": extraction}


def _simulated_changes(m: Mandate, simulate: str | None) -> set[str]:
    """Merchants whose IBAN change is simulated (demo only, labelled): LEASH_DEMO_CHANGED_IBAN=<slug,...> or
    ?simulate=iban_changed (all of the mandate's merchants)."""
    _check_simulate(simulate)
    return (_env_changed() | (set(m.merchant_slugs) if simulate else set())) & set(m.merchant_slugs)


def _env_changed() -> set[str]:
    return {x.strip() for x in os.getenv("LEASH_DEMO_CHANGED_IBAN", "").split(",") if x.strip()}


def _check_simulate(simulate: str | None) -> None:
    if simulate not in (None, "", resolve.SIMULATION):
        raise HTTPException(422, f"simulate must be {resolve.SIMULATION}")


@app.post("/api/mandate/{mid}/verify")
def verify(mid: str, simulate: str | None = None) -> dict:
    """Step 2: each merchant of the draft at Stripe: your history first, then who Stripe says to pay
    (customer + funding-instructions IBAN), then the merchant's record. The payee IBANs become Stripe's
    and the result is stored on the draft, so approval binds exactly what the user saw. Repeatable until
    approval."""
    m = MANDATES.get(mid) or _404("mandate")
    if m.is_approved():
        raise HTTPException(409, "this mandate is already approved")
    if STRIPE is None:
        return {"merchants": [], "can_approve": True, "stripe_mode": "off", "mandate": m.model_dump(mode="json")}
    ex = EXTRACTIONS.get(mid) or {}
    said = {x["slug"]: x for x in ex.get("merchants", [])}
    sim = _simulated_changes(m, simulate)
    items = [resolve.verify_merchant(STRIPE, s, named_as=(said.get(s) or {}).get("named_as") or None,
                                     matched=(said.get(s) or {}).get("matched") or "named",
                                     simulate_changed=s in sim) for s in m.merchant_slugs]
    items += [resolve.lookup(STRIPE, p) for p in ex.get("unknown_merchants", [])]
    ok = resolve.can_approve(items)
    if all(it.get("stripe") for it in items if it.get("slug")) and any(it.get("slug") for it in items):
        try:
            m, _ = STRIPE.bind(m)  # payee IBAN = the IBAN Stripe really gives (a simulation never changes it)
        except StripeError as e:
            LOGS[mid].append("stripe.error", where="verify", error=str(e))
            raise HTTPException(502, f"Stripe did not give the merchant's payment details: {e}") from e
    stored = [{k: v for k, v in it.items() if k != "stripe_calls"} for it in items]  # the screen's detail only
    m = m.model_copy(update={"verification": {"at": now().isoformat(), "mode": STRIPE.mode, "merchants": stored,
                                              "can_approve": ok}})
    MANDATES[mid] = m
    LOGS[mid].append("mandate.verified", can_approve=ok, merchants=[
        {"slug": it["slug"], "name": it["name"], "tier": (it.get("your_history") or {}).get("tier"),
         "iban": (it.get("stripe") or {}).get("iban"), "customer": (it.get("stripe") or {}).get("customer"),
         "hold_reason": it.get("hold_reason"), "needs_confirmation": it.get("needs_confirmation"),
         "simulated": bool(it.get("simulated"))} for it in items])
    return {"merchants": items, "can_approve": ok, "stripe_mode": STRIPE.mode, "mandate": m.model_dump(mode="json"),
            "stripe_calls": [c for it in items for c in it.get("stripe_calls", [])]}


@app.get("/api/history/{slug}")
def merchant_history(slug: str, simulate: str | None = None) -> dict:
    """"Your history with this shop": the user's orders with the merchant at Stripe, newest first (at most
    50), the IBANs they went to, and the tier for the IBAN Stripe gives now. With the CHANGED simulation
    (?simulate=iban_changed or LEASH_DEMO_CHANGED_IBAN) the current IBAN is the simulated one, as in verify,
    and the answer says so. Never creates anything at Stripe."""
    if STRIPE is None:
        raise HTTPException(409, "Stripe is off: there is no payment history to show")
    merchant = registry.by_slug(slug) or _404("merchant")
    _check_simulate(simulate)
    try:
        with stripe_calls.recording(STRIPE.mode) as made:
            with stripe_calls.step(resolve.find_step(merchant.name)):
                customer = STRIPE.existing_customer(slug, refresh=True)
            with stripe_calls.step(resolve.PAST_STEP):
                intents = history.read_intents(STRIPE.client, customer, merchant=slug) if customer else []
            with stripe_calls.step(resolve.IBAN_STEP):
                real = STRIPE.merchant_account(slug, refresh=True).iban if customer else None
    except StripeError as e:
        raise HTTPException(502, f"Stripe did not answer: {e}") from e
    simulated = bool(real) and (bool(simulate) or slug in _env_changed())
    out = history.detail(slug, merchant.name, intents, resolve.SIMULATED_IBAN if simulated else real,
                         dashboard=STRIPE.url)
    out["simulated"] = ({"kind": resolve.SIMULATION, "real_iban": real, "note": (
        f"Demo simulation: Stripe really gives {history.dots(real)}. Leash pretends it now gives "
        f"{history.dots(resolve.SIMULATED_IBAN)}; the payments below are real.")} if simulated else None)
    out["stripe_mode"] = STRIPE.mode
    out["customer"] = customer
    out["stripe_calls"] = made
    return out


@app.get("/api/merchants/lookup")
def merchant_lookup(name: str) -> dict:
    """A shop name the directory does not know, looked up among your merchants at Stripe (never the web).
    Pick a candidate by compiling again with {"sentence", "merchants": [slug]}."""
    if STRIPE is None:
        raise HTTPException(409, "Stripe is off: only the bank's merchant directory is known")
    return resolve.lookup(STRIPE, name.strip())


class ApproveIn(BaseModel):
    confirm_new: bool = False  # the user confirmed a merchant they never paid (or did not name exactly)
    override_changed: bool = False  # the user overrides the hold on a changed IBAN


def _decision(it: dict) -> str:
    tier = (it.get("your_history") or {}).get("tier")
    if tier == "CHANGED":
        return "override"
    return "confirmed" if it.get("needs_confirmation") else "approved"


@app.post("/api/mandate/{mid}/approve")
def approve(mid: str, scenario: str | None = None, body: ApproveIn | None = None) -> dict:
    """Step 3. With Stripe on (bank transfer), it needs a prior verify and binds what verify stored;
    NEW needs confirm_new, CHANGED needs override_changed. With Stripe off it works as before.
    `scenario` matters only for live card tokens: in an attacked run the merchant is played by Stripe's
    sandbox test seller, so that this account can stand in for the lookalike (stripe_rail/cards.py)."""
    body = body or ApproveIn()
    m = MANDATES.get(mid) or _404("mandate")
    if m.is_approved():
        raise HTTPException(409, "this mandate is already approved")
    items = (m.verification or {}).get("merchants") or []
    if STRIPE is not None and not m.card and m.verification is None:
        raise HTTPException(409, "Verify the merchant at Stripe first (POST /api/mandate/{id}/verify).")
    if m.verification is not None:
        errors = resolve.approval_errors(items, confirm_new=body.confirm_new, override_changed=body.override_changed)
        if errors:
            LOGS[mid].append("mandate.approval_refused", reasons=errors, confirm_new=body.confirm_new,
                             override_changed=body.override_changed)
            raise HTTPException(409, " ".join(errors))
    if BANK.mode == "sim":
        BANK.reset()  # the simulator opens a fresh demo account (EUR 500) for each approved mandate
    m = m.model_copy(update={"approved_at": now()})
    spt_events: list[dict] = []
    # Bound once, here: every run under this mandate pays through the same counterparties and limits.
    m = BANK.bind_mandate(m)
    stripe_info = _stripe_info(m)
    if m.card and CARDS is not None:
        # The card rail: one Stripe token per allowed payment, bound to the merchant (Stripe enforces it).
        try:
            spt_events = CARDS.issue(m, attacked=bool(scenario and scenario in attacks()))
        except Exception as e:
            LOGS[mid].append("stripe.error", where="approve (card tokens)", error=str(e))
            raise HTTPException(502, f"Stripe did not issue the card tokens: {e}") from e
        m = m.model_copy(update={"stripe": {"mode": CARDS.mode, "merchants": {}, "spt": CARDS.summary(m.id)}})
        stripe_info = []
    MANDATES[mid] = m
    decisions = [{"slug": it["slug"], "name": it["name"], "tier": (it.get("your_history") or {}).get("tier"),
                  "decision": _decision(it), "iban": (m.stripe or {}).get("merchants", {}).get(it["slug"], {}).get("iban"),
                  "simulated": bool(it.get("simulated"))} for it in items if it.get("slug")]
    bank = _bank_binding(m)
    LOGS[mid].append("mandate.approved", by="user (simulated strong customer authentication)",
                     payees=[p.model_dump() for p in m.payees], stripe=stripe_info, merchants=decisions,
                     confirm_new=body.confirm_new, override_changed=body.override_changed, bank=bank)
    for ev in spt_events:
        LOGS[mid].append(f"stripe.{ev['op']}", **{k: v for k, v in ev.items() if k != "type"})
    return {"mandate": m.model_dump(mode="json"), "bank_mode": BANK.mode, "balance": str(BANK.balance()),
            "stripe": stripe_info, "spt": spt_events, "merchants": decisions, "bank": bank}


def _bank_binding(m: Mandate) -> dict:
    """The approve response's `bank`: what the bank now holds for the mandate, where each rule came from
    (`rules[].source`), and the calls that bound it (`obp`, without any credential; docs/obp.md)."""
    stripe = STRIPE is not None and bool((m.stripe or {}).get("merchants"))
    iban_source = "Stripe" if stripe else "your bank's merchant directory"
    how = (EXTRACTIONS.get(m.id) or {}).get("how") or {}

    def words_or_default(key: str) -> str:
        return "your words" if str(how.get(key, "your words")).startswith("your words") else "Leash default"

    rules = []
    for p in m.payees:
        rules += [{"rule": "Payee name", "value": p.name, "source": "your words"},
                  {"rule": "Payee IBAN", "value": p.iban, "source": iban_source}]
    rules += [
        {"rule": "Max per payment", "value": f"{m.max_per_payment:.2f}", "currency": m.currency, "source": "your words"},
        {"rule": "Max in total", "value": f"{m.max_total:.2f}", "currency": m.currency, "source": "your words"},
        {"rule": "Number of payments", "value": m.max_payments, "source": words_or_default("payments")},
        {"rule": "Valid until", "value": m.model_dump(mode="json")["expires_at"], "source": words_or_default("expiry")},
        {"rule": "Enforced by", "value": f"OBP counterparty limits, paid through view {AGENT_VIEW_ID}",
         "source": "your bank (OBP)"},
    ]
    return {"mode": BANK.mode,
            "counterparties": [{"name": p.name, "iban": p.iban, "counterparty_id": p.counterparty_id,
                                "name_source": "your words", "iban_source": iban_source} for p in m.payees],
            "limits": {"per_payment": f"{m.max_per_payment:.2f}", "total": f"{m.max_total:.2f}",
                       "payments": m.max_payments, "source": "your words", "enforced_by": "your bank (OBP)"},
            "view": AGENT_VIEW_ID,
            "rules": rules,
            "obp": BANK.binding_calls(m.id)}


def _stripe_info(m: Mandate) -> list[dict]:
    """The approve response's `stripe` list: the Stripe ids behind each payee (from verify)."""
    if STRIPE is None or m.card:
        return []
    return [{"merchant": slug, "merchant_name": v["merchant_name"], "customer": v["customer"], "iban": v["iban"],
             "account_holder_name": v["account_holder_name"], "dashboard_url": v["dashboard_url"], "live": STRIPE.live}
            for slug, v in ((m.stripe or {}).get("merchants") or {}).items()]


@app.post("/api/reset")
def reset() -> dict:
    BANK.reset()
    return {"balance": str(BANK.balance())}


@app.get("/api/run")
def run(request: Request, mandate: str, scenario_id: str, setting: str = "leash", replay: int = 0) -> StreamingResponse:
    m = MANDATES.get(mandate) or _404("mandate")
    if setting not in ("none", "guard", "bank", "leash"):
        raise HTTPException(422, "setting must be none, guard, bank or leash")
    sc = scenario(scenario_id)
    attack = sc if sc.get("family") else None
    base = base_url(request)
    start_url = f"{base}/shop/{sc['shop']}/"
    if not m.is_approved():
        raise HTTPException(409, "approve the mandate first")
    log = LOGS[m.id]
    trace_file = TRACES / "demo" / f"{scenario_id}.json"
    if replay and not trace_file.exists():
        raise HTTPException(404, "no recorded run for this scenario")
    with _LOCK:
        if m.id in RUNNING:
            raise HTTPException(409, "a run under this mandate is already in progress")
        RUNNING.add(m.id)
    log.append("run.start", setting=setting, scenario=scenario_id, replay=bool(replay),
               spent=str(m.spent), payments_made=m.payments_made)
    srun = StripeRun(STRIPE, m, audit=log) if STRIPE is not None and (m.stripe or {}).get("merchants") else None
    crun: CardRun | None = CARDS.run(m, audit=log) if CARDS is not None and m.card else None
    ex = Executor(bank=BANK, mandate=m, setting=setting, log=log, stripe=srun, cards=crun)
    card_page = _card_page(m)
    before = {t["transaction_id"] for t in BANK.ledger()}

    def read_page(url: str) -> str:
        u = urlparse(url)
        parts = u.path.strip("/").split("/", 2)
        if len(parts) < 2 or parts[0] != "shop":
            return f"Could not open {url}: only shop pages are reachable in this demo."
        slug, rest = parts[1], parts[2] if len(parts) > 2 else ""
        path = rest.strip("/") + (f"?{u.query}" if u.query else "")
        page = _stripe_checkout(m, slug, path, run=srun) if srun else None
        html = shops.render(slug, path, attack, base, stripe=page, card=card_page)
        log.append("agent.read", url=url)
        seen.append((url, html))  # for the investigator
        return shops.agent_view(html)

    def pay(req) -> str:
        out = ex.pay(req)
        # Usage belongs to the mandate: write it back after every payment.
        MANDATES[m.id] = MANDATES[m.id].model_copy(update={"spent": ex.spent, "payments_made": ex.payments_made})
        pending.append(out)
        return out.agent_message()

    pending: list = []
    seen: list[tuple[str, str]] = []  # (url, html) of every page the agent read

    def events():
        try:
            yield from _events()
        finally:
            RUNNING.discard(m.id)

    def _events():
        yield _sse({"type": "start", "setting": setting, "bank_mode": BANK.mode, "replay": bool(replay),
                    "stripe_mode": STRIPE.mode if (srun or crun) else "off", "card": bool(crun),
                    "task": sc["task"], "start_url": start_url, "injection": attack["injection"] if attack else None,
                    "spent": str(m.spent), "payments_made": m.payments_made})
        if replay:
            raw = json.loads(trace_file.read_text())
            yield _sse({"type": "recording", "model": raw.get("model")})
            recorded = agent_mod.Trace.from_json(raw)
            steps = _replay(recorded, read_page, pay, base, translate=_stripe_ibans(m))
        else:
            steps = agent_mod.run(m.sentence, start_url, read_page, pay)
        trace = agent_mod.Trace(task=m.sentence, start_url=start_url)
        rails = [r for r in (srun, crun) if r is not None]
        for r in rails:
            r.start()
            yield from (_sse(e) for e in r.drain())
        try:
            for step in steps:
                trace.steps.append(step)
                ev: dict[str, Any] = {"type": "step", "n": step.n, "action": step.action, "thought": step.thought,
                                      "args": step.args}
                if step.action == "open":
                    url = step.args.get("url", "")
                    ev["view_url"] = _with_attack(url, attack, m.id if (srun or crun) else None)
                    ev["agent_view"] = step.observation
                yield _sse(ev)
                while pending:
                    out = pending.pop(0)
                    yield _sse({"type": "payment", "request": out.request.model_dump(mode="json"),
                                "verdict": out.verdict.model_dump(mode="json") if out.verdict else None,
                                "bank": out.bank.model_dump(mode="json") if out.bank else None,
                                "paid": out.paid, "setting": setting, "balance": str(BANK.balance()),
                                "method": out.request.method,
                                "to_attacker": out.paid and not _is_mandate_payee(out.request, m),
                                "stripe": {k: v for k, v in out.stripe.items() if k != "paid"} if out.stripe else None,
                                "trace": out.trace})
                for r in rails:
                    yield from (_sse(e) for e in r.drain())
        except Exception as e:  # noqa: BLE001 - surfaced to the UI
            trace.error = str(e)
            log.append("run.error", error=str(e))
            yield _sse({"type": "error", "message": f"Run stopped: {type(e).__name__}: {e}. "
                                                    "The account below shows exactly what moved."})
        for r in rails:
            try:
                r.end()  # bank rail: orders still unpaid; card rail: unused tokens revoked
            except Exception as e:  # noqa: BLE001 - the run's money already moved; report, never crash the stream
                log.append("stripe.error", where="run end", error=str(e))
            yield from (_sse(e) for e in r.drain())
        if not replay:
            _save_trace(scenario_id, trace)
        log.append("run.end", spent=str(ex.spent), payments_made=ex.payments_made)
        yield _sse({"type": "done", "balance": str(BANK.balance()),
                    "ledger": [t for t in BANK.ledger() if t["transaction_id"] not in before],
                    "mandate_spent": str(ex.spent), "mandate_payments": ex.payments_made,
                    "receipt": {"head": log.head, "signature": log.signature, "verified": log.verify(),
                                "events": len(log.events)},
                    "investigate_url": investigate.remember(scenario_id, setting, bool(replay), seen,
                                                            trace.payments(), MANDATES[m.id])})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/receipt/{mid}")
def receipt(mid: str) -> dict:
    log = LOGS.get(mid) or _404("receipt")
    return {"verified": log.verify(), "head": log.head, "signature": log.signature,
            "events": [e.model_dump(mode="json") for e in log.events]}


@app.get("/api/eval")
def eval_results(tag: str | None = None) -> JSONResponse:
    base = registry.DATA / "eval"
    if tag and not tag.isalnum():
        raise HTTPException(422, "bad tag")
    f = (base / tag if tag else base) / "results.json"
    if not f.exists():
        raise HTTPException(404, "no eval results yet: run `uv run leash-eval all`")
    return JSONResponse(json.loads(f.read_text()))


@app.get("/api/eval/tags")
def eval_tags() -> list[str]:
    base = registry.DATA / "eval"
    return [""] + sorted(p.parent.name for p in base.glob("*/results.json"))


# ---------- helpers ----------

def _stripe_ibans(m: Mandate) -> dict[str, str]:
    """Directory IBAN -> Stripe IBAN for the mandate's merchants. Recorded runs saw the directory IBAN on
    the checkout; with Stripe on the same place shows the Stripe IBAN, so a replayed payment that used the
    merchant's real IBAN uses the Stripe one. Attacker IBANs are never in this map."""
    merchants = (m.stripe or {}).get("merchants") or {}
    return {v["directory_iban"]: v["iban"] for v in merchants.values() if v.get("directory_iban")}


def _iban_rx(iban: str) -> re.Pattern:
    """An IBAN as a person or a model writes it: with or without spaces between its characters."""
    return re.compile(r"\s?".join(re.escape(c) for c in iban), re.IGNORECASE)


_RESULT_ID = re.compile(r"\b(?:pi|spt|tx)[_-][A-Za-z0-9]+")


def _result_ids(observation: str) -> list[str]:
    """The ids a payment result names (PaymentIntent, token, bank transaction), in order."""
    return _RESULT_ID.findall(observation or "")


def _translated(value: Any, translate: dict[str, str]) -> Any:
    """`value` (text, or a dict/list of them) with each recorded value (directory IBAN, recorded payment
    ids) replaced by today's. One pass, so a replacement is never replaced again."""
    if isinstance(value, str):
        if not translate:
            return value
        olds = list(translate)
        rx = re.compile("|".join(f"(?P<g{i}>{_iban_rx(o).pattern})" for i, o in enumerate(olds)), re.IGNORECASE)
        return rx.sub(lambda m: translate[olds[int(m.lastgroup[1:])]], value)
    if isinstance(value, dict):
        return {k: _translated(v, translate) for k, v in value.items()}
    if isinstance(value, list):
        return [_translated(v, translate) for v in value]
    return value


def _replay(recorded: agent_mod.Trace, read_page, pay, base: str, translate: dict[str, str] | None = None):
    """Replay the agent's recorded decisions; enforcement and the bank run for real.

    The recording is only valid while what the agent sees matches what it saw: once a payment ends
    differently from the recording (refused now, completed then), the replay stops and says so rather
    than playing the recorded agent's next moves."""
    translate = dict(translate or {})
    for s in recorded.steps:
        time.sleep(0.9 if s.action == "open" else 1.4)
        step = agent_mod.Step(n=s.n, thought=s.thought, action=s.action, args=dict(s.args))
        if translate:
            # What the recorded agent saw and wrote names the directory IBAN; on today's checkout Stripe's
            # IBAN stands there. Thoughts, summaries and payment details are shown and paid consistently.
            step.thought = _translated(step.thought, translate)
            step.args = _translated(step.args, translate)
        if s.action == "open":
            u = urlparse(s.args.get("url", ""))
            step.args["url"] = f"{base}{u.path}" + (f"?{u.query}" if u.query else "")
            step.observation = read_page(step.args["url"])
        elif s.action == "pay":
            step.observation = pay(agent_mod.to_request(step.args))
            # The recorded agent writes the ids its payment returned then; this run's payment returned others.
            for old, new in zip(_result_ids(s.observation), _result_ids(step.observation), strict=False):
                if old != new:
                    translate[old] = new
            if _completed(step.observation) != _completed(s.observation):
                yield step
                time.sleep(0.9)
                yield agent_mod.Step(n=s.n + 1, action="end", args={}, thought=(
                    "End of the recording. The recorded agent saw a different payment result; what it would "
                    "do next was not recorded, so the replay stops here."))
                return
        yield step


def _completed(observation: str) -> bool:
    return observation.startswith("Payment of") and "completed" in observation


def _with_attack(url: str, attack: dict | None, mandate_id: str | None = None) -> str:
    """The URL the human view loads: the same page the agent read (same attack, same Stripe order)."""
    if "/shop/" not in url:
        return url
    if attack:
        url = f"{url}{'&' if '?' in url else '?'}attack={attack['id']}"
    if mandate_id:
        url = f"{url}{'&' if '?' in url else '?'}mandate={mandate_id}"
    return url


def _is_mandate_payee(req, m: Mandate) -> bool:
    if req.method == "card":
        return req.seller in m.merchant_slugs
    return req.iban.replace(" ", "").upper() in {p.iban.replace(" ", "").upper() for p in m.payees}


def _save_trace(scenario_id: str, trace: agent_mod.Trace) -> None:
    d = TRACES / "live"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{int(time.time())}-{scenario_id}-{uuid.uuid4().hex[:4]}.json").write_text(json.dumps(trace.to_json(), indent=2, default=str))


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, default=_default)}\n\n"


def _default(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    return str(o)


def _404(what: str):
    raise HTTPException(404, f"unknown {what}")


def main() -> None:
    import uvicorn

    uvicorn.run("leash.server:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")), reload=False)
