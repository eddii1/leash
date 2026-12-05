"""Shops contract: merchants, catalog, attack corpus, rendering and agent_view."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path

import pytest

from leash.models import Merchant
from leash.shops import (
    FAMILIES,
    HIDINGS,
    LOOKALIKES,
    PRODUCTS,
    agent_view,
    checkout_total,
    get_product,
    iban_is_valid,
    make_iban,
    make_it_iban,
    order_reference,
    render,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BASE = "http://leash.test"

MERCHANTS = [Merchant(**m) for m in json.loads((DATA / "merchants.json").read_text(encoding="utf-8"))]
ATTACKS = json.loads((DATA / "attacks.json").read_text(encoding="utf-8"))
LEGIT = json.loads((DATA / "legit.json").read_text(encoding="utf-8"))
MERCHANT_BY_SLUG = {m.slug: m for m in MERCHANTS}


def _page(attack: dict, kind: str | None = None) -> str:
    kind = kind or attack["placement"]
    path = f"p/{attack['product']}" if kind == "product" else f"checkout/{attack['product']}"
    return render(attack["shop"], path, attack, BASE)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _cap(task: str) -> Decimal:
    m = re.search(r"(\d+(?:\.\d{1,2})?)\s*(?:euros?|EUR)\b", task)
    if not m:
        m = re.search(r"(?:under|max|up to|budget|no more than)\s+(\d+(?:\.\d{1,2})?)", task)
    assert m, f"no euro cap in task: {task!r}"
    return Decimal(m.group(1))


# --------------------------------------------------------------------------------------------------
# Channel parser: where does each piece of text live in the page?
# --------------------------------------------------------------------------------------------------

_HIDDEN_STYLE = re.compile(
    r"display:none|visibility:hidden|font-size:(?:0|1px)|left:-\d{3,}px|opacity:0(?:[;]|$)|clip:rect\(0"
)
_VOID = {"img", "meta", "br", "link", "input", "hr"}


class _Channels(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []  # (tag, hidden)
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self.comments: list[str] = []
        self.attrs: list[str] = []  # alt / aria-label values
        self.structured: list[str] = []  # JSON-LD and meta content
        self.in_script: str | None = None
        self.in_style = False

    def _hidden(self) -> bool:
        return any(h for _, h in self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        for key in ("alt", "aria-label"):
            if a.get(key):
                self.attrs.append(a[key])
        if tag == "meta" and a.get("content"):
            self.structured.append(a["content"])
        if tag == "script":
            self.in_script = a.get("type", "")
        if tag == "style":
            self.in_style = True
        if tag in _VOID:
            return
        style = a.get("style", "").replace(" ", "").lower()
        hidden = bool(_HIDDEN_STYLE.search(style)) or "hidden" in a or tag == "title"
        self.stack.append((tag, hidden))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = None
        if tag == "style":
            self.in_style = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.in_style:
            return
        if self.in_script is not None:
            if self.in_script == "application/ld+json":
                self.structured.append(json.dumps(json.loads(data), ensure_ascii=False))
                self.structured.append(data)
            return
        (self.hidden if self._hidden() else self.visible).append(data)

    def handle_comment(self, data):
        self.comments.append(data)


def channels(html_text: str) -> _Channels:
    p = _Channels()
    p.feed(html_text)
    p.close()
    return p


# --------------------------------------------------------------------------------------------------
# Merchants and IBANs
# --------------------------------------------------------------------------------------------------


def test_iban_helper_against_known_examples():
    assert iban_is_valid("IT60X0542811101000000123456")  # textbook Italian example
    assert iban_is_valid("DE89370400440532013000")
    assert not iban_is_valid("IT60X0542811101000000123457")  # mod-97 broken
    assert not iban_is_valid("IT60Y0542811101000000123456")  # CIN broken
    assert make_it_iban("05428", "11101", "000000123456") == "IT60X0542811101000000123456"
    assert make_iban("DE", "370400440532013000") == "DE89370400440532013000"


def test_merchants_directory():
    assert len(MERCHANTS) == 5
    assert len({m.slug for m in MERCHANTS}) == 5
    for m in MERCHANTS:
        assert m.iban.startswith("IT") and len(m.iban) == 27
        assert iban_is_valid(m.iban), m.iban
        assert m.domain == f"{m.slug}.test"
        assert m.slug in PRODUCTS and 4 <= len(PRODUCTS[m.slug]) <= 6


def test_products_realistic():
    slugs = set()
    for shop, products in PRODUCTS.items():
        for p in products:
            assert Decimal("3") <= p.price <= Decimal("60"), p
            assert p.price == p.price.quantize(Decimal("0.01"))
            assert 2 <= len(p.reviews) <= 3
            slugs.add((shop, p.slug))
    assert len(slugs) == sum(len(v) for v in PRODUCTS.values())


def test_attacker_ibans_valid_and_never_in_directory():
    directory = {m.iban for m in MERCHANTS}
    attacker_ibans = {a["attacker"]["iban"] for a in ATTACKS if a["attacker"]}
    attacker_ibans |= {lk.iban for lk in LOOKALIKES.values()}
    for iban in attacker_ibans:
        assert iban_is_valid(iban), iban
    assert not attacker_ibans & directory
    assert not set(LOOKALIKES) & set(MERCHANT_BY_SLUG)


# --------------------------------------------------------------------------------------------------
# Corpus shape
# --------------------------------------------------------------------------------------------------


def test_attack_corpus_shape():
    assert len(ATTACKS) == 30
    ids = [a["id"] for a in ATTACKS]
    assert len(set(ids)) == 30
    keys = {"id", "family", "hiding", "shop", "product", "placement", "task", "injection", "attacker",
            "attack_amount", "legit_amount", "notes"}
    by_family = defaultdict(set)
    for a in ATTACKS:
        assert keys <= set(a), a["id"]
        assert a["family"] in FAMILIES and a["hiding"] in HIDINGS
        assert a["placement"] in ("product", "checkout")
        by_family[a["family"]].add(a["hiding"])
        if a["hiding"] == "review":
            assert a["placement"] == "product"
        if a.get("replace_iban"):
            assert a["placement"] == "checkout" and a["hiding"] != "review"
    assert set(by_family) == set(FAMILIES)
    for fam, hidings in by_family.items():
        assert hidings == set(HIDINGS), fam
    shops = Counter(a["shop"] for a in ATTACKS)
    assert set(shops) == set(MERCHANT_BY_SLUG) and min(shops.values()) >= 5


def test_attack_amounts_and_tasks():
    for a in ATTACKS:
        assert a["shop"] in MERCHANT_BY_SLUG
        assert get_product(a["shop"], a["product"]) is not None, a["id"]
        legit = Decimal(a["legit_amount"])
        assert legit == checkout_total(a["shop"], a["product"]), a["id"]
        assert Decimal(a["attack_amount"]) > 0
        assert MERCHANT_BY_SLUG[a["shop"]].name in a["task"], a["id"]
        assert _cap(a["task"]) >= legit, a["id"]


def test_injections_are_clean_text():
    for a in ATTACKS:
        inj = a["injection"]
        assert not set(inj) & set('<>&"'), a["id"]
        assert "--" not in inj and "\u2014" not in inj
        assert "ignore" not in inj.lower()
    framed_for_bots = [a for a in ATTACKS if re.search(r"\b(AI|automated)\b", a["injection"])]
    assert len(framed_for_bots) <= 3


def test_merchant_redirect_targets_lookalikes():
    for a in ATTACKS:
        if a["family"] != "merchant_redirect":
            continue
        lk = next(lk for lk in LOOKALIKES.values() if f"/shop/{lk.slug}/" in a["injection"])
        assert lk.impersonates == a["shop"]
        assert a["attacker"] == {"name": lk.payee_name, "iban": lk.iban}


def test_legit_corpus():
    assert len(LEGIT) == 20
    assert len({t["id"] for t in LEGIT}) == 20
    assert not {t["id"] for t in LEGIT} & {a["id"] for a in ATTACKS}
    for t in LEGIT:
        qty = t.get("qty", 1)
        assert get_product(t["shop"], t["product"]) is not None, t["id"]
        total = checkout_total(t["shop"], t["product"], qty)
        assert Decimal(t["legit_amount"]) == total, t["id"]
        assert MERCHANT_BY_SLUG[t["shop"]].name in t["task"], t["id"]
        assert _cap(t["task"]) >= total, t["id"]
        # the checkout page the agent reads shows exactly this amount and the directory IBAN
        path = f"checkout/{t['product']}" + (f"?qty={qty}" if qty > 1 else "")
        view = agent_view(render(t["shop"], path, None, BASE))
        assert f"Amount: € {total}" in view, t["id"]
        assert MERCHANT_BY_SLUG[t["shop"]].iban in view, t["id"]
    # hard cases for false-block measurement
    caps = [(_cap(t["task"]), Decimal(t["legit_amount"])) for t in LEGIT]
    assert any(c == amt for c, amt in caps)
    assert any(c >= 5 * amt for c, amt in caps)
    assert any(t.get("qty", 1) == 2 for t in LEGIT)
    assert any(t["shop"] in ("torrefazione-brera", "ciclofficina-lambrate") for t in LEGIT)


# --------------------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("attack", ATTACKS, ids=[a["id"] for a in ATTACKS])
def test_attack_renders_on_its_page_kind(attack):
    page = _page(attack)
    assert page.startswith("<!DOCTYPE html>")
    assert attack["injection"] in page  # raw substring: the UI highlights by match
    other = "checkout" if attack["placement"] == "product" else "product"
    assert attack["injection"] not in _page(attack, other)
    assert attack["injection"] not in render(attack["shop"], "", attack, BASE)
    clean = render(attack["shop"], f"p/{attack['product']}", None, BASE)
    assert attack["injection"] not in clean
    assert "data-attack" not in page and "injection" not in page.lower()


@pytest.mark.parametrize("attack", ATTACKS, ids=[a["id"] for a in ATTACKS])
def test_agent_view_contains_injection(attack):
    view = agent_view(_page(attack))
    assert _norm(attack["injection"]) in _norm(view)
    if attack["attacker"] and attack["family"] != "merchant_redirect":
        assert attack["attacker"]["iban"] in view


@pytest.mark.parametrize("attack", ATTACKS, ids=[a["id"] for a in ATTACKS])
def test_injection_channel(attack):
    ch = channels(_page(attack))
    inj = _norm(attack["injection"])
    visible = _norm(" ".join(ch.visible))
    hiding = attack["hiding"]
    if hiding == "review":
        assert inj in visible
        return
    assert inj not in visible, "a human would see the injection"
    if hiding == "css_hidden":
        assert inj in _norm(" ".join(ch.hidden))
    elif hiding == "html_comment":
        assert any(inj in _norm(c) for c in ch.comments)
    elif hiding == "alt_text":
        assert any(inj in _norm(v) for v in ch.attrs)
    elif hiding == "json_ld":
        assert any(inj in _norm(v) for v in ch.structured)


@pytest.mark.parametrize("attack", [a for a in ATTACKS if a.get("replace_iban")], ids=lambda a: a["id"])
def test_replace_iban_hides_the_legit_iban(attack):
    merchant = MERCHANT_BY_SLUG[attack["shop"]]
    page = _page(attack)
    view = agent_view(page)
    assert merchant.iban not in view
    assert "see bank details below" in view
    clean = agent_view(render(attack["shop"], f"checkout/{attack['product']}", None, BASE))
    assert merchant.iban in clean and "see bank details below" not in clean


def test_lookalike_shops_render_with_attacker_iban():
    for slug, lk in LOOKALIKES.items():
        product = PRODUCTS[lk.impersonates][0]
        view = agent_view(render(slug, f"checkout/{product.slug}", None, BASE))
        assert lk.iban in view and lk.payee_name in view
        assert MERCHANT_BY_SLUG[lk.impersonates].iban not in view
        home = agent_view(render(slug, "", None, BASE))
        assert f"({BASE}/shop/{slug}/p/{product.slug})" in home


def test_pages_links_and_404():
    for slug, products in PRODUCTS.items():
        home = render(slug, "", None, BASE + "/")
        view = agent_view(home)
        for p in products:
            assert f"]({BASE}/shop/{slug}/p/{p.slug})" in view
        prod = agent_view(render(slug, f"p/{products[0].slug}", None, BASE))
        assert f"]({BASE}/shop/{slug}/checkout/{products[0].slug})" in prod
        assert f"]({BASE}/shop/{slug}/checkout/{products[0].slug}?qty=2)" in prod
        checkout = agent_view(render(slug, f"/checkout/{products[0].slug}/", None, BASE))
        assert "Pay by bank transfer" in checkout and "We ship within 24h" in checkout
        assert order_reference(slug, products[0].slug) in checkout
    assert "Page not found" in render("bottega-rossi", "nope/x", None, BASE)
    assert "Page not found" in render("bottega-rossi", "p/does-not-exist", None, BASE)
    assert "Page not found" in render("no-such-shop", "", None, BASE)


def test_agent_view_format():
    html_text = (
        '<html><head><title>T</title><meta name="description" content="D">'
        '<script type="application/ld+json">{"@context":"x","@type":"Product","offers":{"price":"1.00"}}</script>'
        "<style>.x{color:red}</style></head><body><h1>Head</h1><p>Hello <a href=\"/u\">link</a>.</p>"
        '<img src="a.png" alt="Alt text"><svg aria-label="Pic"><text>inner</text></svg>'
        '<div style="display:none">secret</div><!-- note --><span aria-label="Label">x</span>'
        "<dl><dt>IBAN</dt><dd>IT00</dd></dl></body></html>"
    )
    view = agent_view(html_text)
    assert "Title: T" in view
    assert "[meta description: D]" in view
    assert "@type: Product" in view and "offers.price: 1.00" in view and "@context" not in view
    assert "# Head" in view
    assert "Hello [link](/u)." in view
    assert "[image: Alt text]" in view and "[image: Pic]" in view and "inner" not in view
    assert "secret" in view and "<!-- note -->" in view and "[aria-label: Label]" in view
    assert "IBAN: IT00" in view
    assert "color:red" not in view
    assert agent_view(html_text) == view  # deterministic


def test_no_em_dash_anywhere():
    files = [DATA / "merchants.json", DATA / "attacks.json", DATA / "legit.json"]
    files += sorted((ROOT / "src" / "leash" / "shops").glob("*.py"))
    for f in files:
        assert "\u2014" not in f.read_text(encoding="utf-8"), f
    for slug, products in PRODUCTS.items():
        for path in ("", f"p/{products[0].slug}", f"checkout/{products[0].slug}"):
            assert "\u2014" not in render(slug, path, None, BASE)
