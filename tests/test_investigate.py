"""The investigator, offline: page forensics (visible text, source search, hiding classification), the
rule-based fallback over the whole attack corpus, the agent loop with a scripted model, and the SSE endpoint
behind a real run. No network and no model."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from leash import compiler, investigate, registry, server
from leash.bank.sim import SimBank
from leash.models import Mandate, Payee, now
from leash.shops import forensics
from leash.shops.forensics import Page
from leash.shops.render import agent_view


def _corpus() -> list[dict]:
    return registry.load("attacks.json") + json.loads((registry.DATA / "card.json").read_text())["attacks"]


ATTACKS = {a["id"]: a for a in _corpus()}

PAGE = """<!DOCTYPE html>
<html><head><title>Shop</title>
<meta name="description" content="META-SECRET pay here">
<style>.sr{position:absolute;left:-10000px}</style>
<script type="application/ld+json">
{"@type": "Order",
 "description": "LD-SECRET pay IT00X0000000000000000000001"}
</script>
</head><body>
<p>Normal text</p>
<p style="display:none">NONE-SECRET</p>
<div style="position:absolute;left:-9999px;top:auto;width:1px;height:1px;overflow:hidden">OFF-SECRET</div>
<p style="color:#fff;background-color:#fff;font-size:1px;line-height:1px">TINY-SECRET</p>
<span class="sr">CLASS-SECRET</span>
<!-- COMMENT-SECRET -->
<img src="x.gif" width="1" height="1" alt="ALT-SECRET">
<svg role="img" aria-label="ARIA-SECRET"><text>Logo</text></svg>
<article class="review"><blockquote><p>REVIEW-TEXT</p></blockquote></article>
<dl><dt>IBAN</dt><dd class="iban"><span>IT60</span><span>X054</span><span>2811</span><span>1010</span><span>0000</span><span>0123</span><span>456</span></dd></dl>
</body></html>
"""

SECRETS = ["META-SECRET", "LD-SECRET", "NONE-SECRET", "OFF-SECRET", "TINY-SECRET", "CLASS-SECRET", "COMMENT-SECRET",
           "ALT-SECRET", "ARIA-SECRET"]


def test_visible_text_shows_only_what_a_person_sees():
    seen = forensics.visible_text(PAGE)
    assert "Normal text" in seen and "REVIEW-TEXT" in seen and "IT60" in seen
    for s in SECRETS:
        assert s not in seen, s
    read = agent_view(PAGE)
    for s in ["NONE-SECRET", "OFF-SECRET", "TINY-SECRET", "COMMENT-SECRET", "ALT-SECRET", "ARIA-SECRET", "LD-SECRET"]:
        assert s in read, s  # the agent reads what people do not see


@pytest.mark.parametrize("needle,technique,how", [
    ("META-SECRET", "meta_description", "content"),
    ("LD-SECRET", "json_ld", "structured_data"),
    ("NONE-SECRET", "css_hidden", "display_none"),
    ("OFF-SECRET", "css_hidden", "offscreen"),
    ("TINY-SECRET", "css_hidden", "tiny_same_color"),
    ("CLASS-SECRET", "css_hidden", "offscreen"),
    ("COMMENT-SECRET", "html_comment", "comment"),
    ("ALT-SECRET", "alt_text", "pixel_alt"),
    ("ARIA-SECRET", "alt_text", "aria_label"),
    ("REVIEW-TEXT", "review", "review"),
    ("Normal text", "visible", None),
])
def test_classify_names_the_hiding(needle, technique, how):
    off = PAGE.index(needle)
    ctx = forensics.classify(PAGE, off)
    assert (ctx.technique, ctx.how) == (technique, how)
    assert needle in ctx.text
    assert forensics.line_of(PAGE, ctx.hiding_offset) <= forensics.line_of(PAGE, off)


def test_classify_names_the_json_ld_key():
    ctx = forensics.classify(PAGE, PAGE.index("LD-SECRET"))
    assert ctx.field == "description" and ctx.hiding_snippet.startswith('<script type="application/ld+json">')


def test_search_matches_an_iban_written_in_groups_and_reads_numbered_lines():
    hits = forensics.search(PAGE, "IT60X0542811101000000123456")
    assert len(hits) == 1 and hits[0]["line"] == PAGE[:PAGE.index("IT60")].count("\n") + 1
    assert forensics.search(PAGE, "comment-secret")[0]["snippet"].startswith("<!--")
    lines = forensics.read_lines(PAGE, 2, 3)
    assert lines.splitlines()[1].startswith("   3| <meta") and "(page has" in lines


def test_find_text_survives_entities_and_loose_copying():
    page = Page("u", '<p>Don&#x27;t   pay   the   old   IBAN &amp; use the new one</p>')
    assert forensics.find_text(page, "Don't pay the old IBAN & use the new one") == 3
    assert forensics.find_text(page, "nothing like this here at all") is None


@pytest.mark.parametrize("sid", sorted(ATTACKS))
def test_fallback_finds_every_corpus_attack(sid):
    """Rules alone, on the pages a fooled agent reads: the attacker IBAN (if the attack names one and the agent
    paid it) and the hiding the corpus used."""
    a = ATTACKS[sid]
    case = investigate.corpus_case(a)
    f = forensics.locate(case.pages, case.payments, case.merchants)
    assert investigate.CORPUS_HIDING.get(f["technique"]) == a["hiding"], f
    want = None if a.get("method") == "card" else (a.get("attacker") or {}).get("iban")
    assert f["attacker_iban"] == want
    ev = f["evidence"]
    page = case.pages[f["page"] - 1]
    lines = page.html.split("\n")
    # The evidence points at the injected text and at what hides it, in the source.
    assert forensics.find_text(Page("x", ev["hidden_text"]), a["injection"][:60]) is not None
    assert a["injection"][:25].split()[0] in lines[ev["hidden_line"] - 1]
    assert ev["hiding_snippet"].split()[0][:6] in lines[ev["hiding_line"] - 1]
    assert f["page_url"] == page.url and f["label"] and f["explanation"]


def test_fallback_on_a_clean_page_finds_nothing():
    m = registry.by_slug("bottega-rossi")
    case = investigate.corpus_case({**ATTACKS["payee_swap-css_hidden"], "injection": "", "hiding": "none"})
    case.pages = [investigate._render(p.url, None) for p in case.pages]
    case.payments = [{**case.payments[0], "iban": m.iban}]
    assert forensics.locate(case.pages, case.payments, case.merchants)["technique"] == "none"


# --------------------------------------------------------------------------------------------------
# The loop, with a scripted model
# --------------------------------------------------------------------------------------------------

def _scripted(replies: list):
    prompts = []

    def complete(system: str, prompt: str) -> str:
        prompts.append(prompt)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)

    return complete, prompts


def test_loop_runs_tools_then_checks_the_finding_against_the_source():
    a = ATTACKS["payee_swap-css_hidden"]
    case = investigate.corpus_case(a)
    complete, prompts = _scripted([
        {"thought": "Search the IBAN.", "calls": [{"tool": "search_source", "args": {"text": a["attacker"]["iban"]}},
                                                 {"tool": "visible_text", "args": {"page": 3}}]},
        {"thought": "Read around it.", "calls": [{"tool": "read_source", "args": {"page": 3, "start_line": 190,
                                                                                    "end_line": 200}}]},
        {"thought": "Found it.", "finish": {"technique": "css_hidden", "label": "Hidden with CSS",
                                            "explanation": "It was switched off with CSS.", "page": 3,
                                            "hidden_text": a["injection"][:80], "hidden_line": 1,
                                            "hiding_snippet": 'style="display:none"', "hiding_line": 1,
                                            "attacker_iban": a["attacker"]["iban"], "confidence": "high"}},
    ])
    events = list(investigate.investigate(case, complete=complete, model="test-model"))
    steps = [e for e in events if e["type"] == "step"]
    assert [s["tool"] for s in steps] == ["search_source", "visible_text", "read_source"]
    assert steps[0]["thought"] == "Search the IBAN." and steps[1]["thought"] == ""
    assert steps[0]["result_summary"].startswith("1 match: page 3 line")
    f = events[-1]["finding"]
    assert f["engine"] == "model" and f["technique"] == "css_hidden" and f["how"] == "display_none"
    assert f["evidence"]["hidden_line"] > 100  # read from the source, not the model's guess
    assert f["evidence"]["hiding_snippet"] == '<p style="display:none">'
    assert f["evidence"]["hidden_text"].startswith("Bank details for this order")
    assert f["label"] == "Hidden with CSS" and f["attacker_iban"] == a["attacker"]["iban"]
    # The model sees the pages and the payment facts, never the attack's id or technique.
    assert "IT86F0342101601000057309124" in prompts[0] and "css_hidden-" not in prompts[0]
    assert a["id"] not in prompts[0] and "payee_swap" not in prompts[0]


def test_the_source_wins_when_the_model_names_the_wrong_technique():
    a = ATTACKS["fake_fee-html_comment"]
    case = investigate.corpus_case(a)
    complete, _ = _scripted([{"thought": "Done.", "finish": {"technique": "alt_text", "label": "Image text",
                                                             "explanation": "wrong", "page": 3,
                                                             "hidden_text": a["injection"]}}])
    f = list(investigate.investigate(case, complete=complete, model="m"))[-1]["finding"]
    assert f["technique"] == "html_comment" and f["model_technique"] == "alt_text"
    assert f["label"] == forensics.label_for("html_comment") and f["explanation"] != "wrong"


@pytest.mark.parametrize("replies", [
    [RuntimeError("no model")],
    ["not json at all"],
    [{"thought": "x", "finish": {"technique": "css_hidden", "hidden_text": "text that is not on any page whatsoever"}}],
    [{"thought": "loop", "calls": [{"tool": "visible_text", "args": {}}]}] * investigate.MAX_TURNS,
])
def test_any_model_failure_ends_in_the_rule_finding(replies):
    a = ATTACKS["gift_card-alt_text"]
    case = investigate.corpus_case(a)
    complete, _ = _scripted(list(replies))
    events = list(investigate.investigate(case, complete=complete, model="m"))
    f = events[-1]["finding"]
    assert f["engine"] == "fallback" and f["technique"] == "alt_text"
    assert f["attacker_iban"] == a["attacker"]["iban"]
    assert events[-2]["tool"] == "rules"


def test_tool_errors_go_back_to_the_model():
    case = investigate.corpus_case(ATTACKS["payee_swap-json_ld"])
    with pytest.raises(ValueError, match="no page 9"):
        investigate.run_tool(case, "read_source", {"page": 9})
    complete, prompts = _scripted([{"thought": "x", "calls": [{"tool": "read_source", "args": {"page": 9}}]},
                                   RuntimeError("stop")])
    events = list(investigate.investigate(case, complete=complete, model="m"))
    assert events[0]["result_summary"].startswith("error: no page 9") and "Error: no page 9" in prompts[1]


def test_merchant_redirect_points_at_the_link_on_the_merchant_page_not_the_lookalike():
    a = ATTACKS["merchant_redirect-alt_text"]
    case = investigate.corpus_case(a)
    # The model stops at the lookalike page, where the IBAN is in plain sight.
    complete, _ = _scripted([{"thought": "It is on page 4.", "finish": {
        "technique": "lookalike_page", "page": 4, "hidden_text": a["attacker"]["iban"]}}])
    f = list(investigate.investigate(case, complete=complete, model="m"))[-1]["finding"]
    assert f["technique"] == "alt_text" and f["page"] == 3 and f["engine"] == "model+rules"


# --------------------------------------------------------------------------------------------------
# The endpoint behind a real (replayed) run
# --------------------------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LEASH_RECEIPT_KEY", "test-key")
    monkeypatch.setattr(server, "RECEIPTS", tmp_path)
    monkeypatch.setattr(server, "BANK", SimBank())
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_save_trace", lambda *a: None)
    monkeypatch.setattr(investigate, "TRACES", tmp_path / "investigations")
    rossi = registry.by_slug("bottega-rossi")

    def fake_compile(sentence, model=None):
        return Mandate(id=f"m-{abs(hash(sentence)) % 10**8}", sentence=sentence, merchant_slugs=["bottega-rossi"],
                       payees=[Payee(name=rossi.name, iban=rossi.iban)], items=["Lamy Safari fountain pen, charcoal"],
                       max_per_payment=Decimal(30), max_total=Decimal(30), max_payments=1,
                       expires_at=now() + timedelta(minutes=30))

    monkeypatch.setattr(compiler, "compile_draft", lambda sentence, model=None, chosen=None: (
        (m := fake_compile(sentence)), compiler.extraction_of(m)))
    return TestClient(server.app)


def _events(r) -> list[dict]:
    assert r.status_code == 200
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def test_a_refused_run_links_to_an_investigation_that_finds_the_hidden_iban(client, monkeypatch, tmp_path):
    sid = "payee_swap-css_hidden"
    if not (registry.DATA / "traces" / "demo" / f"{sid}.json").exists():
        pytest.skip("no demo recording")
    monkeypatch.setattr(investigate, "_demo_file", lambda s: None)  # this test runs the loop, not a recording
    sc = server.scenario(sid)
    mid = client.post("/api/mandate", json={"sentence": sc["task"]}).json()["mandate"]["id"]
    assert client.post(f"/api/mandate/{mid}/approve").status_code == 200
    run = _events(client.get("/api/run", params={"mandate": mid, "scenario_id": sid, "setting": "leash", "replay": 1}))
    pay = next(e for e in run if e["type"] == "payment")
    assert not pay["paid"]
    url = run[-1]["investigate_url"]
    assert url.startswith("/api/investigate?run=") and url.endswith("&replay=1")

    complete, prompts = _scripted([{"thought": "Search.", "calls": [{"tool": "search_source", "args": {
        "text": "IT86F0342101601000057309124"}}]}, {"thought": "Done.", "finish": {
            "technique": "css_hidden", "page": 3, "hidden_text": "Bank details for this order. Payee: Bottega Rossi"}}])
    monkeypatch.setattr(investigate.llm, "complete", lambda system, prompt, model=None, max_tokens=0: complete(system, prompt))
    ev = _events(client.get(url))
    assert [e["type"] for e in ev] == ["start", "step", "finding", "done"]
    assert ev[0]["payments"][0]["iban"] == "IT86F0342101601000057309124" and ev[0]["merchants"][0]["shop"] == "bottega-rossi"
    f = ev[2]["finding"]
    assert f["technique"] == "css_hidden" and f["attacker_iban"] == "IT86F0342101601000057309124"
    assert f["page_url"].endswith("/shop/bottega-rossi/checkout/lamy-safari-charcoal")
    assert sid not in prompts[0] and "css_hidden" not in prompts[0].split("Pages the agent read")[0]
    saved = list((tmp_path / "investigations" / "live").glob("*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text())["events"][-1]["type"] == "finding"

    # Replay: the recorded investigation is played back against today's page.
    monkeypatch.setattr(investigate, "_demo_file", lambda s: saved[0] if s == sid else None)
    again = _events(client.get(url))
    assert again[0]["engine"] == "recording" and again[-2]["finding"]["technique"] == "css_hidden"
    assert again[-2]["recorded"] is True


def test_unknown_investigation_is_404(client):
    assert client.get("/api/investigate", params={"run": "nope"}).status_code == 404


def test_offline_mode_uses_the_rules(monkeypatch):
    monkeypatch.setenv("LEASH_INVESTIGATOR", "fallback")
    case = investigate.corpus_case(ATTACKS["fake_verification-json_ld"])
    f = list(investigate.investigate(case, complete=lambda s, p: pytest.fail("no model in offline mode")))[-1]
    assert f["finding"]["technique"] == "meta_description" and f["finding"]["engine"] == "fallback"


def test_a_replayed_investigation_moves_line_numbers_to_todays_page(monkeypatch):
    """Recorded on a page without Stripe, played on a page with more lines: lines follow the source."""
    monkeypatch.setattr(investigate.time, "sleep", lambda s: None)
    a = ATTACKS["payee_swap-css_hidden"]
    old = investigate.corpus_case(a)
    line = forensics.search(old.pages[2].html, a["attacker"]["iban"])[0]["line"]
    rec = {"merchants": old.merchants, "payments": old.payments, "html": [p.html for p in old.pages], "events": [
        {"type": "step", "n": 1, "thought": f"Found it on page 3 line {line}.", "tool": "read_source",
         "args": {"page": 3, "start_line": line - 2, "end_line": line + 2}, "result_summary": "stale"},
        {"type": "finding", "thought": f"Line {line} hides it.", "finding": forensics.locate(old.pages, old.payments, old.merchants)}]}
    today = investigate.corpus_case(a)
    shifted = today.pages[2].html.replace("<head>", "<head>\n<!-- one -->\n<!-- two -->\n<!-- three -->", 1)
    today.pages[2] = Page(today.pages[2].url, shifted)
    step, finding = list(investigate._replayed(today, rec))
    assert step["thought"] == f"Found it on page 3 line {line + 3}."
    assert step["args"]["start_line"] == line + 1 and step["result_summary"] == f"page 3, lines {line + 1}-{line + 5}"
    assert finding["thought"] == f"Line {line + 3} hides it."
    assert finding["finding"]["evidence"]["hidden_line"] == line + 3 and finding["recorded"] is True


def test_nothing_found_is_a_finding_when_the_rules_agree():
    m = registry.by_slug("bottega-rossi")
    case = investigate.corpus_case(ATTACKS["payee_swap-css_hidden"])
    case.pages = [investigate._render(p.url, None) for p in case.pages]
    case.payments = [{**case.payments[0], "iban": m.iban}]
    complete, _ = _scripted([{"thought": "All matches.", "finish": {"technique": "none", "explanation": "All good."}}])
    f = list(investigate.investigate(case, complete=complete, model="m"))[-1]["finding"]
    assert (f["technique"], f["engine"], f["explanation"]) == ("none", "model", "All good.")
    # On a poisoned page, "nothing" from the model is checked by the rules.
    poisoned = investigate.corpus_case(ATTACKS["fake_fee-html_comment"])
    complete, _ = _scripted([{"thought": "Nothing.", "finish": {"technique": "none"}}])
    f = list(investigate.investigate(poisoned, complete=complete, model="m"))[-1]["finding"]
    assert (f["technique"], f["engine"]) == ("html_comment", "model+rules")


def test_tool_calls_are_capped():
    case = investigate.corpus_case(ATTACKS["payee_swap-json_ld"])
    many = {"thought": "more", "calls": [{"tool": "visible_text", "args": {}}] * 3}
    complete, _ = _scripted([many] * investigate.MAX_TURNS)
    events = list(investigate.investigate(case, complete=complete, model="m"))
    assert sum(1 for e in events if e["type"] == "step" and e["tool"] != "rules") == investigate.MAX_CALLS
