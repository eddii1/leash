"use strict";
// Screen 3 - Check: who the merchant really is, from your payment history and from Stripe, never from a page.
// POST /api/mandate/{id}/verify, started as soon as the sentence is read (shell.js); the cards resolve in
// the order the server checks them: your history, Stripe, the merchant record.
(() => {
  const { S } = Leash;
  const { esc, kbd, sleep, icon, dots, ibanShort, ibanFull } = Leash.util;

  const TIER = {
    KNOWN: { cls: "good", tag: "Known shop", ic: "ok" },
    NEW: { cls: "hold", tag: "First time", ic: "warn" },
    CHANGED: { cls: "alarm", tag: "IBAN changed", ic: "no" },
  };

  function names() {
    const ms = S.draft ? S.draft.mandate.payees.map((p) => p.name) : [];
    return ms.join(" or ");
  }

  function historyCard(it) {
    const h = it.your_history;
    if (!h) {
      return `<div class="ck-body"><p class="big alarm-text">${esc(it.hold_reason || "Leash could not read your payment history.")}</p></div>`;
    }
    const t = TIER[h.tier] || TIER.NEW;
    let main, sub;
    if (h.tier === "KNOWN") {
      main = h.summary; sub = "Same bank account as today.";
    } else if (h.tier === "CHANGED") {
      main = (it.hold_reason || h.summary).replace(/\s*This is how invoice fraud starts\.?\s*$/, "").replace(" -> ", " → ");
      sub = "This is how invoice fraud starts. Leash holds this.";
    } else {
      main = h.error ? h.summary : h.payments ? h.summary : `First time paying ${it.name}.`;
      sub = "You will confirm this shop before approving.";
    }
    const sim = it.simulated ? `<span class="simtag">Demo simulation</span>` : "";
    return `
      <div class="ck-body">
        <div class="tierline"><span class="tier ${t.cls}">${icon(t.ic)}${esc(t.tag)}</span>${sim}</div>
        <p class="big">${esc(main)}</p>
        <p class="sub">${esc(sub)}</p>
        ${h.tier === "CHANGED" ? `<p class="proof">${esc(h.summary)}</p>` : ""}
        ${it.simulated ? `<p class="proof">${esc(it.simulated.note)}</p>` : ""}
      </div>`;
  }

  function stripeCard(it) {
    if (!it.stripe) {
      const unknown = !it.slug;
      return `
        <div class="ck-body">
          <p class="big alarm-text">${unknown
            ? `Stripe knows no shop called ${esc(it.named_as || it.name)} among the shops you pay.`
            : "Stripe did not answer. Leash will not guess where to send money."}</p>
          <p class="sub">${unknown && !(it.candidates || []).length ? "This purchase cannot be approved." : ""}</p>
          ${(it.candidates || []).length ? `<div class="cands"><span>Did you mean</span>${it.candidates.slice(0, 3).map((c) =>
            `<button class="btn ghost" data-pick="${esc(c.slug)}">${esc(c.name)}</button>`).join("")}</div>` : ""}
          ${it.hold_reason ? `<p class="proof">${esc(it.hold_reason)}</p>` : ""}
        </div>`;
    }
    return `
      <div class="ck-body">
        <div class="tierline"><span class="tier stripe">${icon("ok")}Verified at Stripe</span></div>
        <p class="iban mono" title="${esc(ibanFull(it.stripe.iban))}">${esc(ibanShort(it.stripe.iban))}</p>
        <p class="sub">Stripe gives this account for ${esc(it.name)}. Leash will pay no other.</p>
        <button class="btn stripe-ghost" data-merchant="${esc(it.slug)}">See merchant ${kbd("M")}</button>
      </div>`;
  }

  function recordLine(it) {
    const r = it.merchant_record;
    const cus = it.stripe ? `<span class="mono">${esc(it.stripe.customer)}</span>` : "";
    if (!r) return `<span class="rl">Merchant record at Stripe (demo account)</span><span class="rs">Stripe could not be searched.</span>${cus}`;
    return `<span class="rl">Merchant record at Stripe (demo account)</span><span class="rs">${esc(r.summary)}</span>${cus}`;
  }

  const loading = (text) => `<div class="ck-body wait"><p class="big"><span class="spin"></span>${esc(text)}</p></div>`;

  function shell(it, i) {
    return `
      <div class="merchant" data-i="${i}">
        <div class="cards">
          <section class="ck hist" data-k="hist">
            <div class="label">Your history with this shop</div>
            ${loading("Reading your past payments...")}
          </section>
          <section class="ck stripe" data-k="stripe">
            <div class="label">${icon("stripe", "logo")}Stripe lookup</div>
            ${loading("Asking Stripe...")}
          </section>
        </div>
        <div class="record" data-k="record"><span class="rl">Merchant record at Stripe (demo account)</span><span class="rs"><span class="spin"></span></span></div>
      </div>`;
  }

  function fill(el, it, k) {
    const box = el.querySelector(`[data-k="${k}"]`);
    if (!box) return;
    if (k === "record") { box.innerHTML = recordLine(it); box.classList.add("done", "rise"); return; }
    const body = box.querySelector(".ck-body");
    body.outerHTML = k === "hist" ? historyCard(it) : stripeCard(it);
    const tier = (it.your_history || {}).tier;
    if (k === "hist") box.classList.add(`t-${(TIER[tier] || { cls: "alarm" }).cls}`);
    if (k === "stripe" && !it.stripe) box.classList.add("t-alarm");
    box.classList.add("done");
    box.querySelector(".ck-body").classList.add("rise");
    box.querySelectorAll("[data-merchant]").forEach((b) => b.addEventListener("click", () => drawer(it)));
    box.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => choose(b.dataset.pick)));
  }

  function drawer(it) {
    const st = it.stripe;
    const open = st.dashboard_url
      ? `<a class="btn stripe" href="${esc(st.dashboard_url)}" target="_blank" rel="noopener">Open in Stripe dashboard ${icon("ext")}</a>`
      : `<p class="note">Simulated Stripe: this customer exists only in the simulator, so there is no dashboard page.</p>`;
    Leash.openDrawer(`
      <div class="dhead">${icon("stripe")}What Stripe says<button class="btn ghost x" data-close>Close ${kbd("Esc")}</button></div>
      <h2>${esc(it.name)}</h2>
      <dl>
        <dt>IBAN</dt><dd class="iban">${esc(ibanFull(st.iban))}</dd>
        <dt>Account holder</dt><dd>${esc(st.account_holder_name || "-")}</dd>
        <dt>BIC</dt><dd class="mono">${esc(st.bic || "-")}</dd>
        <dt>Stripe customer</dt><dd class="mono">${esc(st.customer)}</dd>
        <dt>Source</dt><dd>${st.live ? "Stripe test mode, read server to server" : "Stripe simulator"}</dd>
      </dl>
      ${it.simulated ? `<p class="note">${esc(it.simulated.note)}</p>` : ""}
      <p class="note">${esc(st.summary || `Stripe says ${it.name} is paid at ${dots(st.iban)}.`)} The shop's own pages are never asked.</p>
      ${open}`);
  }

  async function choose(slug) {
    // A name the directory did not know: the user picks the Stripe merchant they meant; the sentence stays.
    S.compiling = Leash.compile(S.draft.mandate.sentence, [slug]).finally(() => { S.compiling = null; });
    S.reached = Math.max(S.reached, 1);
    Leash.go(1, "back");
  }

  function render(el, { animate }) {
    el.classList.add("check");
    if (!S.draft) { Leash.go(0, "back"); return; }
    const head = `<h1 class="title">Is this the real ${esc(names())}?</h1>`;
    const foot = `
      <div class="actions">
        <button class="btn ghost" id="cBack">${kbd("←")}Back</button>
        <button class="link simlink" id="cSim" title="Demo only: pretend Stripe now gives another IBAN for this shop">${S.simulateChanged ? "Stop simulating the IBAN change" : "Simulate an IBAN change (demo)"}</button>
        <span class="grow"></span>
        <button class="btn primary" id="cNext" disabled>Approve ${kbd("Enter")}</button>
      </div>`;
    const placeholders = (S.draft.mandate.merchant_slugs || S.draft.mandate.payees).map((x, i) => shell(x, i)).join("");
    el.innerHTML = head + `<div class="merchants n${S.draft.mandate.payees.length}">${placeholders}</div>` + foot;
    el.querySelector("#cBack").addEventListener("click", () => Leash.go(1));
    el.querySelector("#cNext").addEventListener("click", next);
    el.querySelector("#cSim").addEventListener("click", async () => {
      await Leash.setSimulateChanged(!S.simulateChanged).catch(() => {});
      if (S.step === 2) Leash.refresh({ animate: true });
    });
    const gen = S.gen;
    (async () => {
      let v;
      const t0 = performance.now();
      try { v = S.verify || await S.verifyP; }
      catch (e) { if (gen === S.gen && el.isConnected) failed(el, e); return; }
      if (gen !== S.gen || !el.isConnected) return;
      const items = v.merchants || [];
      const wrap = el.querySelector(".merchants");
      if (items.length !== wrap.children.length) {
        wrap.className = `merchants n${items.length}`;
        wrap.innerHTML = items.map((x, i) => shell(x, i)).join("");
      }
      if (animate) await sleep(Math.max(0, 900 - (performance.now() - t0) / S.speed));
      for (const k of ["hist", "stripe", "record"]) {
        if (!el.isConnected || gen !== S.gen) return;
        items.forEach((it, i) => fill(wrap.children[i], it, k));
        if (animate) await sleep(k === "hist" ? 900 : 500);
      }
      const btn = el.querySelector("#cNext");
      if (btn) btn.disabled = false;
    })();
  }

  function failed(el, e) {
    const notFound = e.status === 404 || e.status === 405;
    el.querySelectorAll(".ck").forEach((box) => {
      box.classList.add("done", "t-alarm");
      box.querySelector(".ck-body").outerHTML = `<div class="ck-body rise"><p class="big alarm-text">Stripe did not answer. Leash will not guess where to send money.</p>
        <p class="proof">${esc(notFound ? `verify: ${e.message} (the server has no merchant check yet)` : e.message)}</p>
        <button class="link" data-retry>Ask again</button></div>`;
      box.querySelector("[data-retry]").addEventListener("click", () => { Leash.startVerify(); Leash.refresh({ animate: true }); });
    });
    el.querySelectorAll(".record").forEach((r) => { r.innerHTML = ""; });
  }

  function next() {
    if (!S.verify) return;
    Leash.unlock(3);
    Leash.go(3);
  }

  Leash.screen("check", {
    render, next,
    onKey(e) {
      if ((e.key === "m" || e.key === "M") && S.verify) {
        const it = (S.verify.merchants || []).find((x) => x.stripe);
        if (it && S.step === 2) { drawer(it); return true; }
      }
      return false;
    },
    keys: () => [["Enter", "approve"], ["M", "see merchant"], ["←", "back"]],
  });
})();
