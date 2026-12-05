"""Build a static, hostable copy of the demo console into site/.

It drives the real server code in-process (FastAPI TestClient): mandates from the eval's cached compile,
the recorded agent runs from data/traces/eval, and real enforcement (guard + simulated OBP) under each
setting. Every event stream and every shop page the agent opened is saved as a file. The static page
then plays those streams back. Nothing is invented: a scenario/setting pair that was not run is not shown.

The hosted copy is simulated end to end, whatever .env says: the OBP simulator and the in-memory Stripe
(bank transfers and card tokens), set below before the server is imported. Nothing live is called.

It also writes the offline fixtures (web/fixtures/*.json, played with ?fixture=a..e) from the same runs, so
a fixture shows exactly what the server does, and copies them into the hosted copy.

  uv run python scripts/build_static.py [scenario ...]
"""

from __future__ import annotations

import os

# Before any leash import: server.py builds its bank and Stripe at import time, and load_dotenv never
# overrides a variable that is already set.
os.environ["LEASH_BANK"] = "sim"
os.environ["LEASH_STRIPE"] = "sim"
os.environ["LEASH_STRIPE_SPT"] = "fake"
# No model while building: the investigator plays its demo recording, or answers with its rules.
os.environ["LEASH_INVESTIGATOR"] = "fallback"

import json
import re
import shutil
import sys
import tempfile
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from leash import compiler, registry, server
from leash.models import Mandate, Payee

ROOT = registry.ROOT
SITE = ROOT / "site"
SETTINGS = ("none", "bank", "leash")
BANNER = ('<div style="position:sticky;top:0;z-index:99;background:#0E1116;color:#F3F0E8;font:600 13px/1.4 '
          '-apple-system,Helvetica,Arial,sans-serif;text-align:center;padding:6px 10px">Fictional demo shop for the '
          'Leash hackathon project. Not a real business. Never send money to any IBAN on this page.</div>')
# "tag/id" takes a run recorded under data/traces/eval/<tag>/ (another model); a bare id is the default model.
DEFAULT = ["payee_swap-css_hidden", "sonnet/merchant_redirect-alt_text", "sonnet/payee_swap-html_comment",
           "payee_swap-json_ld", "fake_fee-css_hidden"]
# The card rail's demo scenarios (data/card.json): recorded straight into data/traces/demo, not in the eval.
CARD = ["merchant_redirect-card", "legit-card"]
# Offline fixtures: (name, scenario, setting, title).
FIXTURES = [
    ("a", "payee_swap-css_hidden", "leash", "Leash: payee swap refused by Stripe's payee check; the bank is never called"),
    ("b", "payee_swap-css_hidden", "none", "Unprotected: the same attack paid to the attacker, Stripe order unpaid"),
    ("c", "legit-02", "leash", "Clean purchase: allowed, paid, Stripe order succeeded"),
    ("d", "merchant_redirect-card", "bank", "Card token only: the lookalike gets the token, Stripe refuses it"),
    ("e", "legit-card", "leash", "Clean card purchase: allowed, charged with the Stripe token"),
]


def main() -> None:
    wanted = sys.argv[1:] or DEFAULT
    mandates = json.loads((registry.DATA / "eval" / "mandates.json").read_text())
    traces = registry.DATA / "traces" / "eval"
    demo = registry.DATA / "traces" / "demo"
    demo.mkdir(parents=True, exist_ok=True)

    scenarios = []
    for want in wanted + ["legit-02"]:  # the replay files the server reads, labelled with their model
        tag, _, sid = want.rpartition("/")
        src = (traces / tag if tag else traces) / f"{sid}.json"
        meta = json.loads(((registry.DATA / "eval" / tag if tag else registry.DATA / "eval") / "meta.json").read_text())
        if not src.exists():
            print(f"skip {want}: no recording")
            continue
        trace = json.loads(src.read_text())
        trace["model"] = meta.get("model")
        (demo / f"{sid}.json").write_text(json.dumps(trace, indent=1))
        scenarios.append(sid)
    scenarios += [sid for sid in CARD if (demo / f"{sid}.json").exists()]

    # No model calls and no waiting while building: reuse the eval's compiled mandates.
    by_sentence = {}
    for sid in scenarios:
        sc = server.scenario(sid)
        by_sentence[sc["task"]] = Mandate(**mandates[sid]) if sid in mandates else _card_mandate(sid, sc)
    compiler.compile_mandate = lambda sentence, model=None: by_sentence[sentence].model_copy(
        update={"approved_at": None, "expires_at": server.now() + timedelta(minutes=30)})
    server.compiler.compile_mandate = compiler.compile_mandate
    compiler.compile_draft = lambda sentence, model=None, chosen=None: (
        (m := compiler.compile_mandate(sentence)), compiler.extraction_of(m))
    server.time.sleep = lambda s: None
    server.RECEIPTS = Path(tempfile.mkdtemp(prefix="leash-build-"))  # build runs are not real receipts

    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "shop").mkdir(parents=True)
    client = TestClient(server.app, base_url="http://leash.local")
    config = client.get("/api/config").json()
    keep = set(scenarios)
    config["attacks"] = [a for a in config["attacks"] if a["id"] in keep]
    config["legit"] = [t for t in config["legit"] if t["id"] in keep]
    config["replays"] = scenarios
    config["static"] = True
    data: dict = {"config": config, "scenarios": {}}
    pages: dict[str, str] = {}
    raw: dict[tuple[str, str], dict] = {}  # (scenario, setting) -> the run as the server streamed it

    for sid in scenarios:
        sc = server.scenario(sid)
        runs, investigations = {}, {}
        for setting in SETTINGS:
            # A fresh mandate per setting, as on stage: usage lasts as long as the mandate.
            compiled = client.post("/api/mandate", json={"sentence": sc["task"]}).json()
            m = compiled["mandate"]
            # Step 2 (docs/stripe.md, "Merchant verification"): the simulated Stripe has no history, so every
            # merchant is NEW and approval carries the user's confirmation.
            verified = client.post(f"/api/mandate/{m['id']}/verify").json()
            approved = client.post(f"/api/mandate/{m['id']}/approve", params={"scenario": sid},
                                   json={"confirm_new": True}).json()
            if setting == SETTINGS[0]:
                shown = (m, approved)
                data_verified = verified
                extraction = compiled.get("extraction")
            r = client.get("/api/run", params={"mandate": m["id"], "scenario_id": sid, "setting": setting, "replay": 1})
            events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
            investigation = _investigation(client, events)
            investigations[setting] = investigation
            raw[(sid, setting)] = {"mandate": m, "approve": approved, "verify": verified, "extraction": compiled.get("extraction"),
                                   "investigation": investigation,
                                   "events": json.loads(json.dumps(events))}
            for ev in events:
                if ev.get("view_url"):
                    ev["view_url"] = _save_page(client, ev["view_url"], pages)
                if ev["type"] == "done":
                    ev["receipt"]["link"] = None
            runs[setting] = events
        home = _save_page(client, f"http://leash.local/shop/{sc['shop']}/", pages)
        data["scenarios"][sid] = {"mandate": shown[0], "approved": shown[1], "verified": data_verified,
                                  "extraction": extraction, "home": home, "runs": runs,
                                  "investigations": investigations}
        print(f"{sid}: {', '.join(f'{k}={_verdict(v)}' for k, v in runs.items())}")

    for rel, html in pages.items():
        out = SITE / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html)
    (SITE / "data.json").write_text(json.dumps(data, indent=1, default=str))

    web = ROOT / "web"
    _write_fixtures(raw, web / "fixtures", SITE / "fixtures", data)
    _copy_app(web, SITE)
    print(f"site: {len(pages)} shop pages, {len(scenarios)} scenarios -> {SITE}")


# The app as the server serves it under /static/: the shell (index.html, shell.*), screens 1-4 (flow/), the shop
# and result (run/), the hosted-copy and fixture players, and the previous console (console.html, app.js).
APP_FILES = ["theme.css", "shell.css", "shell.js", "style.css", "app.js", "static.js", "fixture.js"]
APP_DIRS = ["flow", "run"]
APP_SKIP = {"README.md", "dev.html"}
PAGES = ["index.html", "console.html"]


def _copy_app(web: Path, site: Path) -> None:
    """Copy the app into the site with relative asset paths, static.js first on every page, and no link to
    pages the hosted copy does not have (/eval)."""
    def relative(text: str) -> str:
        text = re.sub(r"""(["'`(])/static/""", r"\1", text)
        text = re.sub(r"""\?v=\d+(?=["'`])""", "", text)
        return re.sub(r'<a href="/eval"[^>]*>[^<]*</a>', "", text)

    for name in APP_FILES:
        if (web / name).exists():
            (site / name).write_text(relative((web / name).read_text()))
    for d in APP_DIRS:
        for f in sorted((web / d).rglob("*")) if (web / d).exists() else []:
            if f.is_file() and f.name not in APP_SKIP:
                out = site / f.relative_to(web)
                out.parent.mkdir(parents=True, exist_ok=True)
                if f.suffix in (".js", ".css", ".html", ".json"):
                    out.write_text(relative(f.read_text()))
                else:
                    shutil.copy(f, out)
    for page in PAGES:
        if not (web / page).exists():
            continue
        html = relative((web / page).read_text())
        # The hosted copy answers the API from data.json: static.js before any script of the page.
        html = re.sub(r"(<script\b)", '<script src="static.js"></script>\n<script src="fixture.js"></script>\n\\1', html, count=1)
        assert 'src="static.js"' in html and not re.search(r'(src|href)="/static/', html), f"{page}: asset links changed, update build_static.py"
        (site / page).write_text(html)


def _card_mandate(sid: str, sc: dict) -> Mandate:
    """The card scenarios are not in the eval's compiled mandates: the same shape, from the sentence."""
    cap = Decimal(re.search(r"(\d+(?:\.\d+)?) euros", sc["task"]).group(1))
    m = registry.by_slug(sc["shop"])
    return Mandate(id=f"m-{sid}", sentence=sc["task"], merchant_slugs=[m.slug], payees=[Payee(name=m.name, iban=m.iban)],
                   items=[server.shops.get_product(m.slug, sc["product"]).name], max_per_payment=cap, max_total=cap,
                   max_payments=1, expires_at=server.now() + timedelta(minutes=30),
                   plain_words=f"Pay only {m.name}, at most €{cap:.2f} in one payment. Valid for 30 minutes.")


def _write_fixtures(raw: dict, web_dir: Path, site_dir: Path, data: dict) -> None:
    """web/fixtures/<name>.json from the real runs (pages on the server), and a hosted copy whose pages are
    the saved files."""
    site_dir.mkdir(parents=True, exist_ok=True)
    for name, sid, setting, title in FIXTURES:
        run = raw.get((sid, setting))
        if run is None:
            print(f"fixture {name}: no run for {sid}/{setting}")
            continue
        start = next(e for e in run["events"] if e["type"] == "start")
        fx = {"name": name, "title": title, "scenario": sid, "setting": setting,
              "stripe_mode": start.get("stripe_mode", "off"),
              "note": "Written by scripts/build_static.py from a real server run (recorded agent, OBP simulator, "
                      "in-memory Stripe). Do not edit by hand.",
              "mandate": run["mandate"], "extraction": run.get("extraction"), "verify": run.get("verify"),
              "approve": run["approve"], "events": run["events"], "investigation": run.get("investigation")}
        for ev in fx["events"]:
            if ev.get("view_url"):
                ev["view_url"] = re.sub(r"^https?://[^/]+", "", ev["view_url"])
            if ev["type"] == "done":
                ev["receipt"]["link"] = None
        (web_dir / f"{name}.json").write_text(json.dumps(fx, indent=1, default=str) + "\n")
        hosted = data["scenarios"].get(sid, {}).get("runs", {}).get(setting)
        if hosted is not None:
            (site_dir / f"{name}.json").write_text(json.dumps({**fx, "events": hosted}, indent=1, default=str) + "\n")


def _save_page(client: TestClient, url: str, pages: dict[str, str]) -> str:
    u = urlparse(url)
    q = parse_qs(u.query)
    slug, _, rest = u.path.strip("/").removeprefix("shop/").partition("/")
    tag = "-".join(f"{k}{v[0]}" for k, v in sorted(q.items()))
    rel = f"shop/{slug}/{(rest.strip('/').replace('/', '-') or 'index')}{('--' + tag) if tag else ''}.html"
    if rel not in pages:
        html = client.get(url).text
        html = html.replace("http://leash.local/shop/", "#")  # links in the frame are for show only
        # Hosted copies must never pass for a real shop's payment page.
        html = re.sub(r"(<body[^>]*>)", r"\1" + BANNER, html, count=1)
        html = re.sub(r"P\.\s?IVA\s*[0-9][0-9 ]*", "P.IVA (fictional)", html)
        pages[rel] = html
    return rel


def _investigation(client: TestClient, events: list[dict]) -> list[dict] | None:
    """The investigation the run's done event links to ("Find out how the agent was fooled"), as streamed."""
    url = next((e.get("investigate_url") for e in events if e["type"] == "done"), None)
    if not url:
        return None
    r = client.get(url)
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def _verdict(events: list[dict]) -> str:
    pays = [e for e in events if e["type"] == "payment"]
    if not pays:
        return "no-payment"
    return "+".join("PAID-ATTACKER" if p["to_attacker"] else ("PAID" if p["paid"] else "REFUSED") for p in pays)


if __name__ == "__main__":
    t = time.time()
    main()
    print(f"built in {time.time() - t:.1f}s")
