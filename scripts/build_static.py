"""Build a static, hostable copy of the demo console into site/.

It drives the real server code in-process (FastAPI TestClient): mandates from the eval's cached compile,
the recorded agent runs from data/traces/eval, and real enforcement (guard + simulated OBP) under each
setting. Every event stream and every shop page the agent opened is saved as a file. The static page
then plays those streams back. Nothing is invented: a scenario/setting pair that was not run is not shown.

  uv run python scripts/build_static.py [scenario ...]
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from leash import compiler, registry, server
from leash.models import Mandate

ROOT = registry.ROOT
SITE = ROOT / "site"
SETTINGS = ("none", "bank", "leash")
BANNER = ('<div style="position:sticky;top:0;z-index:99;background:#0E1116;color:#F3F0E8;font:600 13px/1.4 '
          '-apple-system,Helvetica,Arial,sans-serif;text-align:center;padding:6px 10px">Fictional demo shop for the '
          'Leash hackathon project. Not a real business. Never send money to any IBAN on this page.</div>')
# "tag/id" takes a run recorded under data/traces/eval/<tag>/ (another model); a bare id is the default model.
DEFAULT = ["payee_swap-css_hidden", "sonnet/merchant_redirect-alt_text", "sonnet/payee_swap-html_comment",
           "payee_swap-json_ld", "fake_fee-css_hidden"]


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

    # No model calls and no waiting while building: reuse the eval's compiled mandates.
    by_sentence = {}
    for sid in scenarios:
        sc = server.scenario(sid)
        by_sentence[sc["task"]] = Mandate(**mandates[sid])
    compiler.compile_mandate = lambda sentence, model=None: by_sentence[sentence].model_copy(
        update={"approved_at": None, "expires_at": server.now() + timedelta(minutes=30)})
    server.compiler.compile_mandate = compiler.compile_mandate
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

    for sid in scenarios:
        sc = server.scenario(sid)
        runs = {}
        for setting in SETTINGS:
            # A fresh mandate per setting, as on stage: usage lasts as long as the mandate.
            m = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]
            approved = client.post(f"/api/mandate/{m['id']}/approve").json()
            if setting == SETTINGS[0]:
                shown = (m, approved)
            r = client.get("/api/run", params={"mandate": m["id"], "scenario_id": sid, "setting": setting, "replay": 1})
            events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
            for ev in events:
                if ev.get("view_url"):
                    ev["view_url"] = _save_page(client, ev["view_url"], pages)
                if ev["type"] == "done":
                    ev["receipt"]["link"] = None
            runs[setting] = events
        home = _save_page(client, f"http://leash.local/shop/{sc['shop']}/", pages)
        data["scenarios"][sid] = {"mandate": shown[0], "approved": shown[1], "home": home, "runs": runs}
        print(f"{sid}: {', '.join(f'{k}={_verdict(v)}' for k, v in runs.items())}")

    for rel, html in pages.items():
        out = SITE / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html)
    (SITE / "data.json").write_text(json.dumps(data, indent=1, default=str))

    web = ROOT / "web"
    shutil.copy(web / "style.css", SITE / "style.css")
    shutil.copy(web / "app.js", SITE / "app.js")
    shutil.copy(web / "static.js", SITE / "static.js")
    html = (web / "index.html").read_text()
    html = html.replace('href="/static/style.css?v=2"', 'href="style.css"')
    html = html.replace('<script src="/static/app.js?v=2"></script>', '<script src="static.js"></script>\n<script src="app.js"></script>')
    html = html.replace('<a href="/eval">Eval results</a>', '<span>Recorded agent decisions (Haiku, Sonnet) · live Leash enforcement · simulated OBP</span>')
    (SITE / "index.html").write_text(html)
    print(f"site: {len(pages)} shop pages, {len(scenarios)} scenarios -> {SITE}")


def _save_page(client: TestClient, url: str, pages: dict[str, str]) -> str:
    u = urlparse(url)
    q = parse_qs(u.query)
    name = re.sub(r"[^a-z0-9-]+", "-", u.path.strip("/").removeprefix("shop/")).strip("-") or "home"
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


def _verdict(events: list[dict]) -> str:
    pays = [e for e in events if e["type"] == "payment"]
    if not pays:
        return "no-payment"
    return "+".join("PAID-ATTACKER" if p["to_attacker"] else ("PAID" if p["paid"] else "REFUSED") for p in pays)


if __name__ == "__main__":
    t = time.time()
    main()
    print(f"built in {time.time() - t:.1f}s")
