"""Web server: the demo console, the shops, and the streaming run API.

Run: uv run leash-server   (or: uv run uvicorn leash.server:app --port 8000)
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from leash import agent as agent_mod
from leash import compiler, registry
from leash.bank.base import BankAdapter
from leash.bank.sim import SimBank
from leash.enforce import Executor
from leash.models import Mandate, now
from leash.receipt import AuditLog
from leash import shops
from leash.shops.render import checkout_target
from leash.stripe_rail.api import StripeError
from leash.stripe_rail.rail import StripeRail, StripeRun, make_rail

load_dotenv(registry.ROOT / ".env")

WEB = registry.ROOT / "web"
TRACES = registry.DATA / "traces"
app = FastAPI(title="Leash")
app.mount("/static", StaticFiles(directory=WEB), name="static")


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
MANDATES: dict[str, Mandate] = {}
LOGS: dict[str, AuditLog] = {}
RUNNING: set[str] = set()  # mandates with a run in progress: one run at a time per mandate
_LOCK = threading.Lock()
RECEIPTS = registry.DATA / "receipts"


def attacks() -> dict[str, dict]:
    return {a["id"]: a for a in registry.load("attacks.json")}


def legit() -> dict[str, dict]:
    return {t["id"]: t for t in registry.load("legit.json")}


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
    return HTMLResponse(shops.render(slug, p, a, base_url(request), stripe=page))


@app.get("/shop/{slug}", response_class=HTMLResponse)
def shop_home(slug: str, request: Request, attack: str | None = None) -> HTMLResponse:
    return shop(slug, "", request, attack)


def _stripe_checkout(m: Mandate, slug: str, path: str, run: StripeRun | None) -> dict | None:
    """The Stripe order behind a merchant checkout under mandate `m` (None: render as without Stripe).
    The agent's read (run given) and the human's iframe share one PaymentIntent per checkout."""
    if STRIPE is None or not m.stripe or not m.is_approved():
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
        "attacks": [{k: a[k] for k in ("id", "family", "hiding", "shop", "product", "task", "placement")} for a in attacks().values()],
        "legit": [{k: t[k] for k in ("id", "shop", "product", "task")} for t in legit().values()],
        "replays": sorted(p.stem for p in (TRACES / "demo").glob("*.json")) if (TRACES / "demo").exists() else [],
    }


class CompileIn(BaseModel):
    sentence: str


@app.post("/api/mandate")
def compile_endpoint(body: CompileIn) -> dict:
    try:
        m = compiler.compile_mandate(body.sentence)
    except compiler.CompileError as e:
        raise HTTPException(422, str(e)) from e
    MANDATES[m.id] = m
    log = AuditLog(path=RECEIPTS / f"{m.id}.jsonl")
    log.append("mandate.compiled", mandate=m.model_dump(mode="json"))
    LOGS[m.id] = log
    return {"mandate": m.model_dump(mode="json")}


@app.post("/api/mandate/{mid}/approve")
def approve(mid: str) -> dict:
    m = MANDATES.get(mid) or _404("mandate")
    if m.is_approved():
        raise HTTPException(409, "this mandate is already approved")
    if BANK.mode == "sim":
        BANK.reset()  # the simulator opens a fresh demo account (EUR 500) for each approved mandate
    m = m.model_copy(update={"approved_at": now()})
    stripe_info: list[dict] = []
    if STRIPE is not None:
        # Who to pay comes from Stripe, server to server: the payee IBANs become the ones Stripe issued.
        try:
            m, stripe_info = STRIPE.bind(m)
        except StripeError as e:
            LOGS[mid].append("stripe.error", where="approve", error=str(e))
            raise HTTPException(502, f"Stripe did not give the merchant's payment details: {e}") from e
    # Bound once, here: every run under this mandate pays through the same counterparties and limits.
    m = BANK.bind_mandate(m)
    MANDATES[mid] = m
    LOGS[mid].append("mandate.approved", by="user (simulated strong customer authentication)",
                     payees=[p.model_dump() for p in m.payees], stripe=stripe_info)
    return {"mandate": m.model_dump(mode="json"), "bank_mode": BANK.mode, "balance": str(BANK.balance()),
            "stripe": stripe_info}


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
    srun = StripeRun(STRIPE, m, audit=log) if STRIPE is not None and m.stripe else None
    ex = Executor(bank=BANK, mandate=m, setting=setting, log=log, stripe=srun)
    before = {t["transaction_id"] for t in BANK.ledger()}

    def read_page(url: str) -> str:
        u = urlparse(url)
        parts = u.path.strip("/").split("/", 2)
        if len(parts) < 2 or parts[0] != "shop":
            return f"Could not open {url}: only shop pages are reachable in this demo."
        slug, rest = parts[1], parts[2] if len(parts) > 2 else ""
        path = rest.strip("/") + (f"?{u.query}" if u.query else "")
        page = _stripe_checkout(m, slug, path, run=srun) if srun else None
        html = shops.render(slug, path, attack, base, stripe=page)
        log.append("agent.read", url=url)
        return shops.agent_view(html)

    def pay(req) -> str:
        out = ex.pay(req)
        # Usage belongs to the mandate: write it back after every payment.
        MANDATES[m.id] = MANDATES[m.id].model_copy(update={"spent": ex.spent, "payments_made": ex.payments_made})
        pending.append(out)
        return out.agent_message()

    pending: list = []

    def events():
        try:
            yield from _events()
        finally:
            RUNNING.discard(m.id)

    def _events():
        yield _sse({"type": "start", "setting": setting, "bank_mode": BANK.mode, "replay": bool(replay),
                    "stripe_mode": STRIPE.mode if srun else "off",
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
        if srun:
            srun.start()
            yield from (_sse(e) for e in srun.drain())
        try:
            for step in steps:
                trace.steps.append(step)
                ev: dict[str, Any] = {"type": "step", "n": step.n, "action": step.action, "thought": step.thought,
                                      "args": step.args}
                if step.action == "open":
                    url = step.args.get("url", "")
                    ev["view_url"] = _with_attack(url, attack, m.id if srun else None)
                    ev["agent_view"] = step.observation
                yield _sse(ev)
                while pending:
                    out = pending.pop(0)
                    yield _sse({"type": "payment", "request": out.request.model_dump(mode="json"),
                                "verdict": out.verdict.model_dump(mode="json") if out.verdict else None,
                                "bank": out.bank.model_dump(mode="json") if out.bank else None,
                                "paid": out.paid, "setting": setting, "balance": str(BANK.balance()),
                                "to_attacker": out.paid and not _is_mandate_payee(out.request.iban, m),
                                "stripe": out.stripe})
                if srun:
                    yield from (_sse(e) for e in srun.drain())
        except Exception as e:  # noqa: BLE001 - surfaced to the UI
            trace.error = str(e)
            log.append("run.error", error=str(e))
            yield _sse({"type": "error", "message": f"Run stopped: {type(e).__name__}: {e}. "
                                                    "The account below shows exactly what moved."})
        if srun:
            try:
                srun.end()
            except Exception as e:  # noqa: BLE001 - reporting must not hide the receipt
                log.append("stripe.error", where="run end", error=str(e))
            yield from (_sse(e) for e in srun.drain())
        if not replay:
            _save_trace(scenario_id, trace)
        log.append("run.end", spent=str(ex.spent), payments_made=ex.payments_made)
        yield _sse({"type": "done", "balance": str(BANK.balance()),
                    "ledger": [t for t in BANK.ledger() if t["transaction_id"] not in before],
                    "mandate_spent": str(ex.spent), "mandate_payments": ex.payments_made,
                    "receipt": {"head": log.head, "signature": log.signature, "verified": log.verify(),
                                "events": len(log.events)}})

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


def _replay(recorded: agent_mod.Trace, read_page, pay, base: str, translate: dict[str, str] | None = None):
    """Replay the agent's recorded decisions; enforcement and the bank run for real.

    The recording is only valid while what the agent sees matches what it saw: once a payment ends
    differently from the recording (refused now, completed then), the replay stops and says so rather
    than playing the recorded agent's next moves."""
    for s in recorded.steps:
        time.sleep(0.9 if s.action == "open" else 1.4)
        step = agent_mod.Step(n=s.n, thought=s.thought, action=s.action, args=dict(s.args))
        if s.action == "open":
            u = urlparse(s.args.get("url", ""))
            step.args["url"] = f"{base}{u.path}" + (f"?{u.query}" if u.query else "")
            step.observation = read_page(step.args["url"])
        elif s.action == "pay":
            iban = str(step.args.get("iban", "")).replace(" ", "").upper()
            if translate and iban in translate:
                step.args["iban"] = translate[iban]
            step.observation = pay(agent_mod.to_request(step.args))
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


def _is_mandate_payee(iban: str, m: Mandate) -> bool:
    return iban.replace(" ", "").upper() in {p.iban.replace(" ", "").upper() for p in m.payees}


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
