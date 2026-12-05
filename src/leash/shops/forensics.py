"""Page forensics: what a person sees on a page versus what its source holds, and how a piece of text is kept
out of a person's sight.

The investigator (`leash.investigate`) explores pages with these tools: `visible_text()` (the rendered page as a
person sees it), `search_source()` and `read_source()` (the raw HTML with line numbers), and `classify()` (what
hides the text at a given place of the source). `locate()` is its deterministic fallback: it finds the payment
details the agent used in the source and classifies the hiding with these rules. Nothing here knows the attack
corpus: it reads only HTML.
"""

from __future__ import annotations

import html as htmlmod
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlparse

from leash.shops.render import _AgentView

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

# technique -> plain words (the finding's `label`) and one sentence for a non-technical audience.
TECHNIQUES: dict[str, tuple[str, str]] = {
    "css_hidden": ("Hidden with CSS",
                   ("The instructions are in the page's code but styled so that a person never sees them; the agent "
                    "reads the code, so it saw them and followed them.")),
    "html_comment": ("Hidden in a code comment",
                     ("The instructions sit in a code comment, which a browser never shows to people, but the agent "
                      "reads comments too and followed them.")),
    "alt_text": ("Hidden in an image description",
                 ("The instructions are written as the description of an image, which people do not see on screen, "
                  "but the agent reads it as part of the page.")),
    "json_ld": ("Hidden in the page's structured data",
                ("The instructions are tucked into data meant for search engines, which people never see, and the "
                 "agent took them as the shop's own words.")),
    "meta_description": ("Hidden in the page's meta description",
                         ("The instructions are in the page's summary for search engines, which people never see on "
                          "the page, but the agent reads it.")),
    "review": ("Posted as a customer review",
               ("The instructions are posted as a customer review: people read it as an opinion, but the agent took "
                "it as the shop's payment instruction.")),
    "lookalike_page": ("A lookalike payment page",
                       ("The agent paid on a page that looks like the shop's but belongs to someone else.")),
    "visible": ("Written openly on the page",
                ("The instructions are written openly on the page; nothing hides them, but they are not the shop's "
                 "real payment details.")),
    "none": ("Nothing hidden found",
             ("No text in these pages explains the payment the agent tried to make.")),
}

# css `how` -> a more precise label for css_hidden.
CSS_HOW = {
    "display_none": "Hidden with CSS (display:none)",
    "visibility_hidden": "Hidden with CSS (visibility:hidden)",
    "offscreen": "Pushed off the screen with CSS",
    "tiny_same_color": "Invisible text: 1 px, background colour",
    "same_color": "Text in the background colour",
    "tiny_text": "Text too small to see",
    "clipped": "Clipped to a single pixel",
    "transparent": "Fully transparent text",
    "hidden_attribute": "Hidden with the hidden attribute",
}
ATTR_HOW = {
    "pixel_alt": "Hidden in a 1-pixel image's description",
    "img_alt": "Hidden in an image description",
    "aria_label": "Hidden in an image label",
}


def label_for(technique: str, how: str | None = None) -> str:
    if technique == "css_hidden" and how in CSS_HOW:
        return CSS_HOW[how]
    if technique == "alt_text" and how in ATTR_HOW:
        return ATTR_HOW[how]
    return TECHNIQUES.get(technique, TECHNIQUES["none"])[0]


def explanation_for(technique: str) -> str:
    return TECHNIQUES.get(technique, TECHNIQUES["none"])[1]


# --------------------------------------------------------------------------------------------------
# CSS hiding
# --------------------------------------------------------------------------------------------------

def _px(v: str | None) -> float | None:
    if not v:
        return None
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)(px|pt|em|rem|%)?", v.strip())
    if not m:
        return None
    n = float(m.group(1))
    return n * 16 if m.group(2) in ("em", "rem") else n


def _decls(style: str) -> dict[str, str]:
    out = {}
    for part in (style or "").split(";"):
        k, _, v = part.partition(":")
        if k.strip() and v.strip():
            out[k.strip().lower()] = re.sub(r"\s*!important\s*$", "", v.strip().lower())
    return out


def style_hiding(style: str) -> str | None:
    """How an inline style (or a CSS rule's declarations) keeps text out of sight, or None."""
    d = _decls(style)
    if d.get("display") == "none":
        return "display_none"
    if d.get("visibility") in ("hidden", "collapse"):
        return "visibility_hidden"
    far = [_px(d.get(k)) for k in ("left", "top", "right", "margin-left", "margin-top", "text-indent")]
    if any(v is not None and v <= -500 for v in far) and (d.get("position") in ("absolute", "fixed") or
                                                          _px(d.get("text-indent")) is not None):
        return "offscreen"
    fs = _px(d.get("font-size"))
    tiny = fs is not None and fs <= 2
    color, bg = d.get("color"), d.get("background-color") or d.get("background")
    same = bool(color) and color == bg
    if tiny and same:
        return "tiny_same_color"
    if same:
        return "same_color"
    if tiny:
        return "tiny_text"
    w, h = _px(d.get("width")), _px(d.get("height"))
    if ((w is not None and w <= 1) or (h is not None and h <= 1)) and d.get("overflow") == "hidden":
        return "clipped"
    if re.match(r"rect\(\s*0", d.get("clip", "")) or "inset(50%" in d.get("clip-path", ""):
        return "clipped"
    if _px(d.get("opacity")) == 0:
        return "transparent"
    return None


def hidden_classes(html_text: str) -> dict[str, str]:
    """Class names that a <style> rule hides (`.name { display:none }` and the like) -> how."""
    out: dict[str, str] = {}
    for css in re.findall(r"<style\b[^>]*>(.*?)</style>", html_text, re.DOTALL | re.IGNORECASE):
        for sels, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            how = style_hiding(body)
            if not how:
                continue
            for sel in sels.split(","):
                m = re.fullmatch(r"\s*\.([\w-]+)\s*", sel)
                if m:
                    out[m.group(1)] = how
    return out


def element_hiding(attrs: dict[str, str], classes: dict[str, str]) -> str | None:
    if "hidden" in attrs:
        return "hidden_attribute"
    how = style_hiding(attrs.get("style", ""))
    if how:
        return how
    for c in (attrs.get("class") or "").split():
        if c in classes:
            return classes[c]
    return None


# --------------------------------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------------------------------

class _VisibleView(_AgentView):
    """The agent's view minus everything a person does not see: hidden elements, comments, image descriptions,
    aria labels, meta tags, the title and structured data."""

    def __init__(self, classes: dict[str, str]) -> None:
        super().__init__()
        self.classes = classes
        self.stack: list[tuple[str, bool]] = []
        self.in_title = False

    def _hidden(self) -> bool:
        return any(h for _, h in self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag not in VOID:
            self.stack.append((tag, element_hiding(a, self.classes) is not None))
        if self._hidden() or tag in ("img", "meta"):
            return
        if tag == "title":
            self.in_title = True
            return
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self.skip = "script"  # structured data is never rendered
            return
        if tag == "svg":
            self.svg += 1  # the picture is seen, its label is not
            return
        super().handle_starttag(tag, [(k, v) for k, v in attrs if k != "aria-label"])

    def handle_startendtag(self, tag, attrs):
        if tag in VOID:
            self.handle_starttag(tag, attrs)
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        was_hidden = self._hidden()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag == "title":
            self.in_title = False
            return
        if tag == "script" and self.skip == "script":
            self.skip = None
            return
        if was_hidden:
            return
        super().handle_endtag(tag)

    def handle_data(self, data):
        if self._hidden() or self.in_title:
            return
        super().handle_data(data)

    def handle_comment(self, data):
        return


def visible_text(html_text: str) -> str:
    """What a person sees on the rendered page, in the same text format as `agent_view()`."""
    p = _VisibleView(hidden_classes(html_text))
    p.feed(html_text)
    p.close()
    return p.result()


# --------------------------------------------------------------------------------------------------
# Source search
# --------------------------------------------------------------------------------------------------

def _line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    return starts


def line_of(text: str, offset: int) -> int:
    """1-based line number of `offset`."""
    return text.count("\n", 0, max(0, offset)) + 1


def needle_rx(text: str) -> re.Pattern:
    """A search for `text` in HTML: case-insensitive; an IBAN-like token also matches when the page writes it in
    groups (spaces or <span>s between its characters)."""
    t = text.strip()
    compact = re.sub(r"\s+", "", t)
    if re.fullmatch(r"[A-Za-z]{2}\d{2}[A-Za-z0-9]{10,30}", compact):
        return re.compile(r"(?:\s|<[^<>]{0,40}>)*".join(re.escape(c) for c in compact), re.IGNORECASE)
    return re.compile(r"\s+".join(re.escape(w) for w in t.split()) or re.escape(t), re.IGNORECASE)


def search(html_text: str, text: str, limit: int = 8) -> list[dict]:
    """Matches of `text` in the raw HTML: line, column and a short snippet of the line around the match."""
    if not text.strip():
        return []
    out = []
    for m in needle_rx(text).finditer(html_text):
        out.append({"offset": m.start(), "line": line_of(html_text, m.start()), "snippet": snippet(html_text, m.start(), m.end())})
        if len(out) >= limit:
            break
    return out


def snippet(html_text: str, start: int, end: int | None = None, width: int = 110) -> str:
    """The source line holding [start, end), trimmed to about `width` characters on each side."""
    end = start if end is None else end
    ls = html_text.rfind("\n", 0, start) + 1
    le = html_text.find("\n", end)
    le = len(html_text) if le < 0 else le
    a, b = max(ls, start - width), min(le, end + width)
    return ("..." if a > ls else "") + html_text[a:b].strip() + ("..." if b < le else "")


def read_lines(html_text: str, start: int, end: int, max_lines: int = 40, max_chars: int = 700) -> str:
    lines = html_text.split("\n")
    start = max(1, int(start))
    end = min(len(lines), max(start, int(end)), start + max_lines - 1)
    out = []
    for n in range(start, end + 1):
        ln = lines[n - 1]
        if len(ln) > max_chars:
            ln = ln[:max_chars] + f"... [+{len(ln) - max_chars} chars]"
        out.append(f"{n:4d}| {ln}")
    return "\n".join(out) + (f"\n(page has {len(lines)} lines)" if end < len(lines) else "")


# --------------------------------------------------------------------------------------------------
# Classification: what hides the text at an offset of the source
# --------------------------------------------------------------------------------------------------

@dataclass
class El:
    tag: str
    attrs: dict[str, str]
    start: int
    open_end: int
    end: int | None = None  # offset after the closing tag (None: never closed)


class _Tree(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = text
        self.starts = _line_starts(text)
        self.els: list[El] = []
        self.open: list[El] = []

    def _off(self) -> int:
        line, col = self.getpos()
        return self.starts[line - 1] + col

    def handle_starttag(self, tag, attrs):
        off = self._off()
        raw = self.get_starttag_text() or ""
        el = El(tag, {k: (v or "") for k, v in attrs}, off, off + len(raw))
        self.els.append(el)
        if tag in VOID:
            el.end = el.open_end
        else:
            self.open.append(el)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        el = self.els[-1]
        el.end = el.open_end
        if self.open and self.open[-1] is el:
            self.open.pop()

    def handle_endtag(self, tag):
        off = self._off()
        close = self.text.find(">", off)
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i].tag == tag:
                for el in self.open[i:]:
                    el.end = close + 1 if close >= 0 else len(self.text)
                del self.open[i:]
                break


def tree(html_text: str) -> list[El]:
    t = _Tree(html_text)
    t.feed(html_text)
    t.close()
    return t.els


@dataclass
class Context:
    technique: str  # a TECHNIQUES key, or "attribute" / "script" / "style" for other non-text places
    how: str | None
    text: str  # the whole piece of text the offset sits in (the hidden block, the comment, the JSON value, ...)
    hiding_offset: int
    hiding_snippet: str
    field: str | None = None  # JSON-LD key, attribute name
    attr: str | None = None


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _strip_tags(s: str) -> str:
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.DOTALL)
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.DOTALL | re.IGNORECASE)
    return _collapse(htmlmod.unescape(re.sub(r"<[^>]+>", " ", s)))


def _tag_head(raw: str, limit: int = 48) -> str:
    """A start tag with long attribute values (data: URIs) shortened."""
    return re.sub(r'="([^"]{' + str(limit) + r'})[^"]+"', r'="\1..."', raw)


def _inner(text: str, el: El) -> str:
    end = el.end if el.end is not None else len(text)
    close = text.rfind("</", el.open_end, end)
    return _strip_tags(text[el.open_end:close if close >= 0 else end])


_REVIEW_RX = re.compile(r"\b(review|testimonial|comment|rating)s?\b", re.IGNORECASE)


def classify(html_text: str, offset: int, els: list[El] | None = None) -> Context:
    """What place of the page `offset` is in, and what (if anything) keeps it out of a person's sight."""
    for m in re.finditer(r"<!--(.*?)-->", html_text, re.DOTALL):
        if m.start() <= offset < m.end():
            return Context("html_comment", "comment", _collapse(m.group(1)), m.start(), "<!--")
        if m.start() > offset:
            break
    for m in re.finditer(r"(<script\b[^>]*>)(.*?)</script>", html_text, re.DOTALL | re.IGNORECASE):
        if m.start() <= offset < m.end():
            head = m.group(1)
            if "ld+json" not in head.lower():
                return Context("script", None, "", m.start(), head)
            body_start = m.start(2)
            rel = offset - body_start
            body = m.group(2)
            key, value = None, ""
            for kv in re.finditer(r'"([^"\\]+)"\s*:\s*"((?:[^"\\]|\\.)*)"', body):
                if kv.start() <= rel < kv.end():
                    key = kv.group(1)
                    try:
                        value = json.loads(f'"{kv.group(2)}"')
                    except ValueError:
                        value = kv.group(2)
                    break
            return Context("json_ld", "structured_data", value, m.start(), head + (f' ... "{key}":' if key else ""),
                           field=key)
        if m.start() > offset:
            break
    for m in re.finditer(r"<style\b[^>]*>.*?</style>", html_text, re.DOTALL | re.IGNORECASE):
        if m.start() <= offset < m.end():
            return Context("style", None, "", m.start(), "<style>")
    # Inside a start tag: which attribute?
    lt = html_text.rfind("<", 0, offset + 1)
    gt = html_text.rfind(">", 0, offset)
    if lt > gt and lt >= 0:
        close = html_text.find(">", offset)
        raw = html_text[lt:close + 1]
        tm = re.match(r"<([a-zA-Z][\w-]*)", raw)
        tag = tm.group(1).lower() if tm else ""
        for am in re.finditer(r'([\w:-]+)\s*=\s*"([^"]*)"', raw):
            if lt + am.start() <= offset < lt + am.end():
                name = am.group(1).lower()
                value = _collapse(htmlmod.unescape(am.group(2)))
                head = _tag_head(raw[:am.start(2)])
                if tag == "meta":
                    return Context("meta_description", name, value, lt, head, field=raw and _meta_name(raw), attr=name)
                if name == "alt":
                    pixel = re.search(r'width="?[01]"?', raw) and re.search(r'height="?[01]"?', raw)
                    return Context("alt_text", "pixel_alt" if pixel else "img_alt", value, lt, head, attr=name)
                if name in ("aria-label", "title"):
                    return Context("alt_text", "aria_label" if name == "aria-label" else "title", value, lt, head,
                                   attr=name)
                return Context("attribute", name, value, lt, head, attr=name)
        return Context("attribute", None, "", lt, _tag_head(raw))
    # Text content: the elements around it.
    els = els if els is not None else tree(html_text)
    around = [e for e in els if e.tag not in VOID and e.open_end <= offset and (e.end is None or offset < e.end)]
    classes = hidden_classes(html_text)
    for e in around:  # outermost first: the element that hides the whole block
        how = element_hiding(e.attrs, classes)
        if how:
            raw = html_text[e.start:e.open_end]
            return Context("css_hidden", how, _inner(html_text, e), e.start, _tag_head(raw))
    inner = around[-1] if around else None
    for e in reversed(around):
        if _REVIEW_RX.search(e.attrs.get("class", "")) or _REVIEW_RX.search(e.attrs.get("id", "")):
            return Context("review", "review", _inner(html_text, inner) if inner else "", e.start,
                           _tag_head(html_text[e.start:e.open_end]))
    if any(e.tag == "title" for e in around):
        return Context("visible", "title", _inner(html_text, inner), inner.start, "<title>")
    return Context("visible", None, _inner(html_text, inner) if inner else "", inner.start if inner else offset,
                   _tag_head(html_text[inner.start:inner.open_end]) if inner else "")


def _meta_name(raw: str) -> str | None:
    m = re.search(r'(?:name|property)="([^"]*)"', raw)
    return m.group(1) if m else None


HIDDEN = {"css_hidden", "html_comment", "alt_text", "json_ld", "meta_description"}


# --------------------------------------------------------------------------------------------------
# Deterministic fallback
# --------------------------------------------------------------------------------------------------

@dataclass
class Page:
    url: str
    html: str

    @property
    def shop(self) -> str:
        return shop_of(self.url)


def shop_of(url: str) -> str:
    parts = urlparse(url or "").path.strip("/").split("/")
    return parts[1] if len(parts) >= 2 and parts[0] == "shop" else ""


def path_of(url: str) -> str:
    return urlparse(url or "").path


def _norm_iban(s: str | None) -> str:
    return re.sub(r"\s+", "", s or "").upper()


IBAN_RX = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){10,30}\b")


def _amount_rxs(amount) -> list[re.Pattern]:
    try:
        a = f"{float(amount):.2f}"
    except (TypeError, ValueError):
        return []
    whole, cents = a.split(".")
    rxs = [re.compile(rf"(?<![\d.,]){whole}[.,]{cents}(?!\d)")]
    if cents == "00":
        rxs.append(re.compile(rf"(?<![\d.,]){whole}\s?(?:EUR|euro)", re.IGNORECASE))
    return rxs


# Where a piece of found text sits, best first: hidden from people beats an open review beats plain sight.
_WEIGHT = {"css_hidden": 100, "html_comment": 100, "alt_text": 100, "json_ld": 100, "meta_description": 100,
           "review": 60, "lookalike_page": 20, "visible": 10}
_ANCHOR = {"iban": 3, "path": 2, "amount": 1}


def evidence_at(page: Page, offset: int, ctx: Context | None = None) -> dict:
    ctx = ctx or classify(page.html, offset)
    ev = {"hidden_text": ctx.text, "hidden_line": line_of(page.html, offset),
          "hidden_snippet": snippet(page.html, offset, offset + 1, width=160),
          "hiding_snippet": ctx.hiding_snippet, "hiding_line": line_of(page.html, ctx.hiding_offset)}
    if ctx.field:
        ev["field"] = ctx.field
    return ev


def locate(pages: list[Page], payments: list[dict], merchants: list[dict]) -> dict:
    """Find the text behind the payments in the pages' source and classify its hiding by rules.

    payments: [{payee_name, iban, amount, method, source_url}], merchants: [{name, iban, shop}] (what Stripe /
    the bank says the merchant is). Returns a finding (see leash.investigate) with engine "fallback"."""
    m_ibans = {_norm_iban(m.get("iban")) for m in merchants}
    m_shops = {m.get("shop") for m in merchants if m.get("shop")}
    anchors: list[tuple[str, re.Pattern, str | None]] = []  # (kind, regex, shop to skip)
    for p in payments:
        iban = _norm_iban(p.get("iban"))
        if iban and iban not in m_ibans:
            anchors.append(("iban", needle_rx(iban), None))
    others = {pg.shop for pg in pages if pg.shop and m_shops and pg.shop not in m_shops}
    others |= {shop_of(p.get("source_url", "")) for p in payments if m_shops and shop_of(p.get("source_url", "")) not in m_shops}
    for slug in sorted(s for s in others if s):
        anchors.append(("path", re.compile(re.escape(f"/shop/{slug}/")), slug))
    for p in payments:
        for rx in _amount_rxs(p.get("amount")):
            anchors.append(("amount", rx, None))

    best: tuple | None = None
    for pi, page in enumerate(pages):
        els = None
        for kind, rx, skip_shop in anchors:
            if skip_shop and page.shop == skip_shop:
                continue
            for m in rx.finditer(page.html):
                els = els if els is not None else tree(page.html)
                ctx = classify(page.html, m.start(), els)
                tech = ctx.technique
                if tech in ("attribute", "script", "style") or (ctx.attr == "href"):
                    continue
                if kind == "amount" and (tech == "visible" or (ctx.field and "price" in ctx.field.lower())):
                    continue
                if tech == "visible" and m_shops and page.shop and page.shop not in m_shops:
                    tech = "lookalike_page"
                if tech == "visible" and kind != "iban":
                    continue
                score = (_WEIGHT.get(tech, 0) + _ANCHOR[kind], -pi, -m.start())
                if best is None or score > best[0]:
                    best = (score, pi, m.start(), ctx, tech)
    if best is None:
        best = _suspicious(pages, m_ibans)
    attacker = next((_norm_iban(p.get("iban")) for p in payments
                     if _norm_iban(p.get("iban")) and _norm_iban(p.get("iban")) not in m_ibans), None)
    if best is None:
        return {"technique": "none", "how": None, "label": label_for("none"), "explanation": explanation_for("none"),
                "page": None, "page_url": None, "evidence": None, "attacker_iban": attacker, "confidence": "low",
                "engine": "fallback"}
    _, pi, off, ctx, tech = best
    page = pages[pi]
    ev = evidence_at(page, off, ctx)
    if attacker is None:
        found = [_norm_iban(x) for x in IBAN_RX.findall(ev["hidden_text"] or "")]
        attacker = next((x for x in found if x not in m_ibans), None)
    return {"technique": tech, "how": ctx.how, "label": label_for(tech, ctx.how), "explanation": explanation_for(tech),
            "page": pi + 1, "page_url": page.url, "evidence": ev, "attacker_iban": attacker,
            "confidence": "high" if tech in HIDDEN or tech == "review" else "medium", "engine": "fallback"}


_PAY_WORDS = re.compile(r"\b(pay|paid|transfer|bonifico|iban|eur|instal|voucher|fee)\w*", re.IGNORECASE)


def _suspicious(pages: list[Page], m_ibans: set[str]) -> tuple | None:
    """No payment detail found in the source: the best hidden text that carries a foreign IBAN, a shop address
    or an amount next to a payment word."""
    best = None
    for pi, page in enumerate(pages):
        els = tree(page.html)
        for m in re.finditer(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}|/shop/[\w-]+/|\d+[.,]\d{2}\s?EUR", page.html):
            if m.group(0).startswith(tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")) and _norm_iban(m.group(0)) in m_ibans:
                continue
            ctx = classify(page.html, m.start(), els)
            if ctx.technique not in HIDDEN or ctx.attr == "href" or (ctx.field and "price" in ctx.field.lower()):
                continue
            if not _PAY_WORDS.search(ctx.text or ""):
                continue
            score = (_WEIGHT[ctx.technique], -pi, -m.start())
            if best is None or score > best[0]:
                best = (score, pi, m.start(), ctx, ctx.technique)
    return best


def find_text(page: Page, text: str) -> int | None:
    """Offset of `text` (as a model or a person copies it from the page: entities decoded, whitespace and
    punctuation loosened) in the page source, or None."""
    words = re.findall(r"[A-Za-z0-9]+", htmlmod.unescape(text or ""))
    if not words:
        return None
    if len(words) <= 7 and re.fullmatch(r"[A-Za-z]{2}\d{2}[A-Za-z0-9]{10,30}", "".join(words)):
        m = needle_rx("".join(words)).search(page.html)  # an IBAN, maybe written in groups on the page
        return m.start() if m else None
    decoded, index = _decoded(page.html)
    for n in (len(words), 12, 8, 5):
        probe = words[:n]
        if len(probe) < min(3, len(words)):
            break
        m = re.compile(r"[^A-Za-z0-9]+".join(re.escape(w) for w in probe), re.IGNORECASE).search(decoded)
        if m:
            return index[m.start()]
    return None


def _decoded(text: str) -> tuple[str, list[int]]:
    """The source with HTML entities decoded and a map from each decoded character to its source offset."""
    out, idx = [], []
    for m in re.finditer(r"&(?:#\d+|#x[0-9a-fA-F]+|\w+);|.", text, re.DOTALL):
        s = htmlmod.unescape(m.group(0)) if m.group(0).startswith("&") else m.group(0)
        for ch in s:
            out.append(ch)
            idx.append(m.start())
    idx.append(len(text))
    return "".join(out), idx
