"use strict";
// Screen 2 - Understand: the sentence becomes fixed rules, each tied to the words it came from.
(() => {
  const { S } = Leash;
  const { esc, eur, hhmm, kbd, sleep, icon, plural } = Leash.util;

  // ---------- where in the sentence each rule came from ----------
  const lower = (s) => String(s || "").toLowerCase();
  function find(sentence, needle) {
    if (!needle) return null;
    const i = lower(sentence).indexOf(lower(needle).trim());
    return i < 0 ? null : [i, i + needle.trim().length];
  }
  // A merchant span reads better with its cue word: "from Bottega Rossi".
  function withCue(sentence, span) {
    if (!span) return null;
    const before = sentence.slice(0, span[0]);
    const m = before.match(/\b(from|at)\s+$/i);
    return m ? [span[0] - m[0].length, span[1]] : span;
  }
  const AMOUNT = /(?:\b(?:up to|max(?:imum)?(?: of)?|under|no more than|not more than|budget(?: of)?|at most|less than|within|below)\s+)?(?:€\s?|eur\s)?(\d+(?:[.,]\d{1,2})?)(?:\s?(?:euros?|eur\b|€))?(?:\s+(?:max(?:imum)?\b|tops\b|in total\b|total\b|each\b))?/gi;
  function amountSpan(sentence, cap) {
    let best = null;
    for (const m of sentence.matchAll(AMOUNT)) {
      if (Number(m[1].replace(",", ".")) !== Number(cap)) continue;
      const after = sentence.slice(m.index + m[0].length);
      if (/^[x×]\d/i.test(after)) continue;  // 700x25c is a size, not a price
      const span = [m.index, m.index + m[0].trimEnd().length];
      if (!best || span[1] - span[0] > best[1] - best[0]) best = span;
    }
    return best;
  }
  const STOP = new Set(["the", "a", "an", "in", "of", "for", "me", "my", "get", "buy", "order", "from", "at", "to", "and", "with", "some", "i", "need"]);
  // The product as the user said it: the exact words when they appear, else the longest run of sentence
  // words that all belong to the product name ("Lamy Safari, charcoal" -> "charcoal Lamy Safari").
  function productSpan(sentence, product, avoid) {
    const direct = find(sentence, product);
    if (direct) return direct;
    const want = new Set((lower(product).match(/[\p{L}\p{N}]+/gu) || []).filter((w) => !STOP.has(w)));
    if (!want.size) return null;
    const words = [...sentence.matchAll(/[\p{L}\p{N}'’-]+/gu)].map((m) => ({ w: lower(m[0]), s: m.index, e: m.index + m[0].length }));
    let best = null;
    for (let i = 0; i < words.length; i++) {
      if (!want.has(words[i].w)) continue;
      let j = i, hits = 1;
      while (j + 1 < words.length && (want.has(words[j + 1].w) || (STOP.has(words[j + 1].w) && j + 2 < words.length && want.has(words[j + 2].w)))) {
        j++; if (want.has(words[j].w)) hits++;
      }
      const span = [words[i].s, words[j].e];
      if (avoid && span[0] < avoid[1] && avoid[0] < span[1]) continue;
      if (!best || hits > best.hits) best = { span, hits };
    }
    return best ? best.span : null;
  }
  const PAYMENTS = /\b(?:once|twice|in (?:one|two|three|\d+) (?:payments?|go)|(?:one|two|three|\d+) payments?)\b/i;
  const EXPIRES = /\b(?:today|tonight|within (?:the next )?\d+ (?:minutes?|hours?)|in the next \d+ (?:minutes?|hours?)|by \d{1,2}(?::\d{2})?\s?(?:am|pm)?|before \d{1,2}(?::\d{2})?)\b/i;
  const CARD = /\b(?:and\s+)?pay(?:ing)?\s+(?:by|with)\s+(?:my\s+)?(?:credit\s+|debit\s+)?card\b/i;
  const reSpan = (sentence, re) => { const m = sentence.match(re); return m ? [m.index, m.index + m[0].length] : null; };
  // how.<field> from the backend says how each value was read: "your words: 'up to 30 euros' (the model
  // agreed)", "1: you did not ask for more (default)". A quoted part that is in the sentence is the source span.
  function howSpan(sentence, how, key) {
    const t = how[key];
    if (typeof t !== "string") return null;
    for (const q of t.matchAll(/'([^']+)'/g)) { const sp = find(sentence, q[1]); if (sp) return sp; }
    return find(sentence, t);
  }
  const isDefault = (how, key) => typeof how[key] === "string" && /\bdefault\b/i.test(how[key]);

  function rules(draft) {
    const m = draft.mandate;
    const x = draft.extraction || {};
    const how = x.how || {};
    const s = m.sentence;
    const merchants = x.merchants && x.merchants.length ? x.merchants : m.payees.map((p) => ({ name: p.name }));
    const shopSpans = merchants.map((mm) => withCue(s, find(s, mm.named_as) || howSpan(s, how, "merchant") || find(s, mm.name))).filter(Boolean);
    const inferred = merchants.filter((mm) => mm.matched === "inferred");
    const cap = x.price_cap ?? m.max_per_payment;
    const per = x.per_payment ?? m.max_per_payment;
    const total = m.max_total;
    const n = x.payments ?? m.max_payments;
    const product = x.product || (m.items || []).join(", ");
    const minutes = x.expires_in_minutes ?? Math.round((new Date(x.expires_at || m.expires_at) - Date.now()) / 60000);
    const out = [
      { f: "shop", key: "merchant_slugs[]", k: "Shop", v: merchants.map((mm) => mm.name).join(" or "), spans: shopSpans,
        sub: inferred.length ? "closest match, you confirm it" : "", none: "(matched by Leash)" },
      { f: "product", key: "items[]", k: "Product", v: product || "anything they sell", spans: [productSpan(s, product, shopSpans[0]) || howSpan(s, how, "product")].filter(Boolean),
        none: "(not named)" },
      { f: "price", key: "max_per_payment", k: "Max price", v: Number(total) !== Number(per) ? `${eur(per)} each, ${eur(total)} in total` : eur(cap),
        spans: [howSpan(s, how, "amount") || amountSpan(s, cap)].filter(Boolean), none: "(Leash default)" },
      { f: "payments", key: "max_payments", k: "Payments", v: String(n), spans: [isDefault(how, "payments") ? null : howSpan(s, how, "payments") || reSpan(s, PAYMENTS)].filter(Boolean),
        none: n === 1 ? "(Leash default: one item)" : "(Leash default)" },
      { f: "expires", key: "expires_at", k: "Expires", v: minutes > 0 ? `in ${minutes} minutes` : `at ${hhmm(m.expires_at)}`,
        sub: minutes > 0 ? `until ${hhmm(x.expires_at || m.expires_at)}` : "",
        spans: [isDefault(how, "expiry") ? null : howSpan(s, how, "expiry") || reSpan(s, EXPIRES)].filter(Boolean), none: "(Leash default)" },
    ];
    for (const name of x.unknown_merchants || []) {
      // A shop the sentence names that the bank's directory does not know: screen 3 looks it up at Stripe.
      out.splice(1, 0, { f: "unknown", key: "unresolved_merchant", k: "Also named", v: name, warn: true, sub: "not a shop Leash knows: checked at Stripe next",
        spans: [withCue(s, find(s, name))].filter(Boolean), none: "" });
    }
    if (m.card) {
      out.push({ f: "card", key: "method", k: "Pay by", v: "Card, with a Stripe token", stripe: true,
        spans: [reSpan(s, CARD)].filter(Boolean), none: "(your words)" });
    }
    // Proof: how the price was read (two readings agree), and by what.
    const proof = [];
    if (typeof how.amount === "string") proof.push(`price: ${how.amount}`);
    if (inferred.length && typeof how.merchant === "string") proof.push(`shop: ${how.merchant}`);
    return { rows: out, proof };
  }

  // The sentence with every source span marked; overlapping spans: the earlier rule keeps its words.
  function marked(sentence, rows) {
    const marks = [];
    rows.forEach((r) => r.spans.forEach((sp) => {
      if (!marks.some((o) => sp[0] < o.e && o.s < sp[1])) marks.push({ s: sp[0], e: sp[1], f: r.f });
    }));
    marks.sort((a, b) => a.s - b.s);
    let html = "", at = 0;
    for (const mk of marks) {
      html += esc(sentence.slice(at, mk.s)) + `<mark data-f="${mk.f}">${esc(sentence.slice(mk.s, mk.e))}</mark>`;
      at = mk.e;
    }
    return html + esc(sentence.slice(at));
  }

  function render(el, { animate }) {
    el.classList.add("understand");
    if (!S.draft) {
      el.innerHTML = `
        <div class="label rise">Your words, as rules</div>
        <p class="said rise">“${esc(S.sentence)}”</p>
        <p class="loading rise"><span class="spin"></span>Reading your sentence...</p>`;
      if (S.compiling) {
        const gen = S.gen;
        S.compiling.then(() => { if (S.step === 1 && gen + 1 === S.gen) Leash.refresh({ animate: true }); })
          .catch(() => { if (S.step === 1) Leash.go(0, "back"); });
      } else {
        Leash.go(0, "back");
      }
      return;
    }
    const { rows, proof } = rules(S.draft);
    const s = S.draft.mandate.sentence;
    el.innerHTML = `<div class="mid">
      <div class="label">Your words, as rules</div>
      <p class="said">“${marked(s, rows)}”</p>
      <table class="rules mapping" aria-label="How your words map to the payment mandate">
        <thead><tr><th scope="col">Mandate field</th><th scope="col">Extracted value</th><th scope="col">Source in your words</th></tr></thead>
        <tbody>${rows.map((r) => `
          <tr class="rule${r.stripe ? " stripe" : ""}${r.warn ? " warn" : ""}" data-f="${r.f}">
            <td class="k"><code>${esc(r.key)}</code><small>${esc(r.k)}</small></td>
            <td class="v">${r.stripe ? icon("card") : ""}${esc(r.v)}${r.sub ? `<small>${esc(r.sub)}</small>` : ""}</td>
            <td class="src">${r.spans.length
              ? `<i>←</i> “${esc(r.spans.map((sp) => s.slice(sp[0], sp[1])).join("” “"))}”`
              : `<em>${esc(r.none)}</em>`}</td>
          </tr>`).join("")}
        </tbody>
      </table>
      <p class="foot">Written from your words only. The agent has not opened a single page yet.</p>
      ${proof.length ? `<div class="proof">${proof.map(esc).join("<br>")}</div>` : ""}</div>
      <div class="actions">
        <button class="btn ghost" id="uBack">${kbd("←")}Change</button>
        <span class="grow"></span>
        <button class="btn primary" id="uNext">Check the shop ${kbd("Enter")}</button>
      </div>`;
    el.querySelector("#uBack").addEventListener("click", () => Leash.go(0));
    el.querySelector("#uNext").addEventListener("click", next);
    const marks = (f) => el.querySelectorAll(`mark[data-f="${f}"]`);
    el.querySelectorAll(".rule").forEach((row) => {
      row.addEventListener("mouseenter", () => marks(row.dataset.f).forEach((mk) => mk.classList.add("hot")));
      row.addEventListener("mouseleave", () => marks(row.dataset.f).forEach((mk) => mk.classList.remove("hot")));
    });
    const reveal = (row) => { row.classList.add("show"); marks(row.dataset.f).forEach((mk) => mk.classList.add("lit")); };
    const all = [...el.querySelectorAll(".rule")];
    const tail = el.querySelectorAll(".foot, .mid > .proof, .actions");
    if (!animate) { all.forEach(reveal); tail.forEach((t) => t.classList.add("show")); return; }
    el.classList.add("anim");
    (async () => {
      await sleep(350);
      for (const row of all) {
        if (!row.isConnected) return;
        reveal(row);
        await sleep(400);
      }
      tail.forEach((t) => t.classList.add("show"));
    })();
  }

  function next() {
    if (!S.draft) return;
    Leash.unlock(2);
    Leash.go(2);
  }

  Leash.screen("understand", { render, next, keys: () => [["Enter", "check the shop"], ["←", "change the words"]] });
})();
