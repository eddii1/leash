"use strict";
// Screen 3 - Check: who the merchant really is, from your payment history and from Stripe, never from a page.
// POST /api/mandate/{id}/verify, started as soon as the sentence is read (shell.js); the cards resolve in
// the order the server checks them: your history, Stripe, the merchant record.
(() => {
  const { S } = Leash;
  const { esc, kbd, sleep, icon, dots, ibanShort, ibanFull, eur, hhmm, day } = Leash.util;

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
        ${it.matched === "inferred" && it.confirm_reason ? `<p class="sub hold-text">${esc(it.confirm_reason)}</p>` : ""}
        ${it.simulated ? `<p class="proof">${esc(it.simulated.note)}</p>` : ""}
        <button class="btn hist-ghost" data-history="${esc(it.slug)}">See your history ${kbd("H")}</button>
      </div>`;
  }

  // ---------- your history drawer: GET /api/history/{slug} ----------
  function historyUrl(it) {
    let url = (it.your_history && it.your_history.history_url) || `/api/history/${encodeURIComponent(it.slug)}`;
    if (S.simulateChanged && !/simulate=/.test(url)) url += (url.includes("?") ? "&" : "?") + "simulate=iban_changed";
    return url;
  }
  const when = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
  const money = (x, cur) => (x == null ? "" : (String(cur || "EUR").toUpperCase() === "EUR" ? "€" : `${cur} `) + Number(x).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

  async function historyDrawer(it) {
    const head = `<div class="dhead hist">${icon("shield")}Your history with this shop<button class="btn ghost x" data-close>Close ${kbd("Esc")}</button></div>
      <h2>${esc(it.name)}</h2>`;
    Leash.openDrawer(`${head}<p class="note"><span class="spin"></span> Reading your past payments at Stripe...</p>`);
    let hx;
    const stillOpen = () => document.getElementById("drawer").classList.contains("on");
    try { hx = await Leash.api(historyUrl(it)); }
    catch (e) {
      if (!stillOpen()) return;
      Leash.openDrawer(`${head}<p class="note alarm-text">Leash could not read your payment history: ${esc(e.message)}</p>`);
      return;
    }
    if (!stillOpen()) return;
    const tier = hx.tier || (it.your_history || {}).tier;
    const t = TIER[tier] || TIER.NEW;
    const now = Leash.util.norm((hx.current_iban && hx.current_iban.iban_full) || (it.stripe ? it.stripe.iban : ""));
    const seen = (hx.ibans_seen || []).slice();
    const nowSeen = seen.some((x) => Leash.util.norm(x.iban_full || x.iban) === now || dots(x.iban_full || x.iban) === dots(now));
    const ibanRows = seen.map((x) => {
      const paid = x.paid ?? x.count;
      const fresh = !x.count;
      return `<li class="${fresh ? "bad" : ""}"><span class="mono">${esc(dots(x.iban_full || x.iban))}</span>
        <span>${fresh ? "never paid" : `${paid ? esc(Leash.util.plural(paid, "payment")) : "no paid order"}${x.first ? `, ${esc(day(x.first))}${x.last && day(x.last) !== day(x.first) ? ` to ${esc(day(x.last))}` : ""}` : ""}`}</span></li>`;
    });
    if (now && !nowSeen && tier === "CHANGED") {
      ibanRows.push(`<li class="bad"><span class="mono">${esc(dots(now))}</span><span>Stripe gives it now: you never paid it${it.simulated ? " (demo simulation)" : ""}</span></li>`);
    }
    const pays = hx.payments || [];
    const list = pays.length ? pays.map((p) => `
      <li>
        <div class="pl1"><span class="pd">${esc(when(p.date))}</span><span class="pa">${esc(money(p.amount, p.currency))}</span></div>
        <div class="pl2"><span class="mono${tier === "CHANGED" && now && Leash.util.norm(p.iban_full || "") !== now ? "" : ""}">${esc(dots(p.iban_full || p.iban))}</span>
          <span class="pill ${p.status === "succeeded" ? "ok" : "wait"}">${esc(p.status || "")}</span>
          <span class="pp">${esc([p.product, p.order_ref].filter(Boolean).join(" · "))}</span>
          ${p.dashboard_url ? `<a class="plink" href="${esc(p.dashboard_url)}" target="_blank" rel="noopener">Stripe ${icon("ext")}</a>` : ""}</div>
      </li>`).join("") : `<li class="empty">No payments to this shop yet.</li>`;
    Leash.openDrawer(`${head}
      <div class="hsum"><span class="tier ${t.cls}">${icon(t.ic)}${esc(t.tag)}</span><p>${esc(hx.summary || (it.your_history || {}).summary || "")}</p>
        ${tier === "CHANGED" && hx.hold_reason ? `<p class="hold alarm-text">${esc(hx.hold_reason.replace(" -> ", " → "))}</p>` : ""}</div>
      ${ibanRows.length ? `<div><div class="label">Accounts you paid</div><ul class="ibans">${ibanRows.join("")}</ul></div>` : ""}
      <div class="hlist"><div class="label">Your payments, newest first${hx.total != null && pays.length ? ` · ${esc(money(hx.total, (pays[0] || {}).currency))} in total` : ""}</div><ul class="pays">${list}</ul></div>
      ${hx.simulated && hx.simulated.note ? `<p class="note">${esc(hx.simulated.note)}</p>` : ""}
      ${LeashCalls.list(hx.stripe_calls || LeashCalls.forMerchant(S.verify, it).filter((c) => LeashCalls.bucket(c) === "hist"))}
      ${hx.source ? `<p class="proof">${esc(hx.source)}${hx.customer ? ` · ${esc(hx.customer)}` : ""}</p>` : ""}`);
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
    const see = `<button class="btn stripe-ghost" data-merchant="${esc(it.slug)}">See merchant ${kbd("M")}</button>`;
    const h = it.your_history || {};
    if (S.draft && S.draft.mandate.card) {
      // A card purchase: what binds the payment is the Stripe token, not an IBAN (the IBAN stays in the drawer).
      const m = S.draft.mandate;
      return `
      <div class="ck-body">
        <div class="tierline"><span class="tier stripe">${icon("ok")}Verified at Stripe</span></div>
        <p class="big">${icon("card", "cardic")}A card token only ${esc(it.name)} can charge</p>
        <p class="tokfacts">${esc(eur(m.max_per_payment))} max<i class="dot">·</i>once<i class="dot">·</i>until ${esc(hhmm(m.expires_at))}</p>
        <p class="sub">Stripe issues it when you approve. Any other seller is refused by Stripe.</p>
        ${see}
      </div>`;
    }
    if (h.tier === "CHANGED") {
      // The verdict is the history card's; this card only states what Stripe gives now, and what was paid before.
      return `
      <div class="ck-body">
        <div class="tierline"><span class="tier hold">${icon("warn")}Stripe now gives</span></div>
        <p class="iban mono hold-text" title="${esc(ibanFull(it.stripe.iban))}">${esc(ibanShort(it.stripe.iban))}</p>
        <p class="sub">You paid <s class="mono">${esc(ibanShort(h.last_iban))}</s> before.</p>
        ${see}
      </div>`;
    }
    return `
      <div class="ck-body">
        <div class="tierline"><span class="tier stripe">${icon("ok")}Verified at Stripe</span></div>
        <p class="iban mono" title="${esc(ibanFull(it.stripe.iban))}">${esc(ibanShort(it.stripe.iban))}</p>
        <p class="sub">Stripe gives this account for ${esc(it.name)}. Leash will pay no other.</p>
        ${see}
      </div>`;
  }

  function recordLine(it) {
    const r = it.merchant_record;
    const cus = it.stripe ? `<span class="mono">${esc(it.stripe.customer)}</span>` : "";
    if (!r) return `<span class="rl">Merchant record at Stripe (demo account)</span><span class="rs">Stripe could not be searched.</span>${cus}`;
    return `<span class="rl">${esc(r.label || "Merchant record at Stripe (demo account)")}</span><span class="rs">${esc(r.summary)}</span>${cus}`;
  }

  const loading = (text) => `<div class="ck-body wait"><p class="big"><span class="spin"></span>${esc(text)}</p></div>`;

  function shell(it, i) {
    if (it && typeof it === "object" && "your_history" in it && !it.slug) {
      // A name the bank's directory does not know: one wide card, looked up at Stripe (never the web).
      return `
      <div class="merchant" data-i="${i}">
        <section class="ck stripe unres" data-k="unres">
          <div class="label">${icon("stripe", "logo")}You also named “${esc(it.named_as || it.name)}”</div>
          ${loading("Asking Stripe...")}
        </section>
      </div>`;
    }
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
    if (k === "unres") {
      const c = it.candidates || [];
      box.querySelector(".ck-body").outerHTML = `<div class="ck-body rise">
        <p class="big alarm-text">${c.length ? `Leash does not know “${esc(it.named_as || it.name)}”. Did you mean one of your Stripe shops?`
          : `Stripe knows no shop called “${esc(it.named_as || it.name)}” among the shops you pay. This purchase cannot be approved.`}</p>
        ${c.length ? `<div class="cands">${c.slice(0, 3).map((x) => `<button class="btn ghost" data-pick="${esc(x.slug)}">${esc(x.name)}</button>`).join("")}</div>` : ""}
        <p class="proof">Leash never looks shops up on the web.</p></div>`;
      box.classList.add("done", "t-alarm");
      box.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => choose(b.dataset.pick)));
      return;
    }
    const body = box.querySelector(".ck-body");
    body.outerHTML = k === "hist" ? historyCard(it) : stripeCard(it);
    const tier = (it.your_history || {}).tier;
    if (k === "hist") box.classList.add(`t-${(TIER[tier] || { cls: "alarm" }).cls}`);
    if (k === "stripe" && !it.stripe) box.classList.add("t-alarm");
    if (k === "stripe" && it.stripe && tier === "CHANGED" && !(S.draft && S.draft.mandate.card)) box.classList.add("t-hold");
    box.classList.add("done");
    box.querySelector(".ck-body").classList.add("rise");
    box.querySelectorAll("[data-merchant]").forEach((b) => b.addEventListener("click", () => drawer(it)));
    box.querySelectorAll("[data-history]").forEach((b) => b.addEventListener("click", () => historyDrawer(it)));
    box.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => choose(b.dataset.pick)));
  }

  // ---------- the Stripe calls behind the cards ----------
  function allCalls() {
    const v = S.verify;
    if (!v) return [];
    const per = (v.merchants || []).some((m) => Array.isArray(m.stripe_calls));
    return per ? (v.merchants || []).flatMap((it) => LeashCalls.forMerchant(v, it)) : (v.stripe_calls || []);
  }
  // "This demo | In production (Stripe Connect)": the same strip, two sources. Remembered across purchases.
  async function setCallsView(el, view) {
    const prod = await LeashCalls.production();
    S.callsView = prod ? view : "demo";
    const host = el.querySelector(".scallhost");
    if (!host) return;
    host.innerHTML = LeashCalls.strip(allCalls(), { view: S.callsView, prod });
    if (S.callsView !== "demo") return;
    // back to the demo view mid-check: show what had already arrived, keep the rest for the cards still loading
    if (el._callsDone) LeashCalls.reveal(el);
    else (el._callsShown || []).forEach((b) => LeashCalls.reveal(el, b));
  }
  async function prodDrawer() {
    const prod = await LeashCalls.production();
    if (!prod) return;
    Leash.openDrawer(`
      <div class="dhead">${icon("stripe")}${esc(prod.title || "In production (Stripe Connect)")}<button class="btn ghost x" data-close>Close ${kbd("Esc")}</button></div>
      <h2>How Leash checks a shop in production</h2>
      ${LeashCalls.prodList(prod)}`);
  }
  function callsDrawer() {
    if (S.callsView === "prod") { prodDrawer(); return; }
    const calls = allCalls();
    if (!calls.length) return;
    Leash.openDrawer(`
      <div class="dhead">${icon("stripe")}Every request, as sent<button class="btn ghost x" data-close>Close ${kbd("Esc")}</button></div>
      <h2>What Leash asked Stripe</h2>
      ${LeashCalls.list(calls, { open: true, title: `${calls.length} call${calls.length === 1 ? "" : "s"} for ${names()}` })}
      <p class="note">Read only: checking a shop never creates or moves anything at Stripe.</p>`);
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
        <dt class="iban">IBAN</dt><dd class="iban">${esc(ibanFull(st.iban))}</dd>
        <dt>Account holder</dt><dd>${esc(st.account_holder_name || "-")}</dd>
        <dt>BIC</dt><dd class="mono">${esc(st.bic || "-")}</dd>
        <dt>Stripe customer</dt><dd class="mono">${esc(st.customer)}</dd>
        <dt>Source</dt><dd>${st.live ? "Stripe test mode, read server to server" : "Stripe simulator"}</dd>
      </dl>
      ${it.simulated ? `<p class="note">${esc(it.simulated.note)}</p>` : ""}
      <p class="note">${esc(st.summary || `Stripe says ${it.name} is paid at ${dots(st.iban)}.`)} The shop's own pages are never asked.</p>
      ${open}
      ${LeashCalls.list(LeashCalls.forMerchant(S.verify, it).filter((c) => LeashCalls.bucket(c) === "stripe"))}`);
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
    el.innerHTML = `<div class="mid">${head}<div class="merchants n${S.draft.mandate.payees.length}">${placeholders}</div><div class="scallhost"></div></div>` + foot;
    el.addEventListener("click", (e) => {
      if (e.target.closest("[data-calls-expand]")) callsDrawer();
      const v = e.target.closest("[data-calls-view]");
      if (v) setCallsView(el, v.dataset.callsView);
    });
    const prodP = LeashCalls.production();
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
      if (items.length !== wrap.children.length || items.some((x) => !x.slug)) {
        wrap.className = `merchants n${items.length}`;
        wrap.innerHTML = items.map((x, i) => shell(x, i)).join("");
      }
      const prod = await prodP;
      if (gen !== S.gen || !el.isConnected) return;
      el.querySelector(".scallhost").innerHTML = LeashCalls.strip(allCalls(), { view: prod ? S.callsView || "demo" : "demo", prod });
      Leash.renderKeys();
      if (animate) await sleep(Math.max(0, 900 - (performance.now() - t0) / S.speed));
      for (const k of ["hist", "stripe", "unres", "record"]) {
        if (!el.isConnected || gen !== S.gen) return;
        if (k === "unres" && items.every((x) => x.slug)) continue;
        items.forEach((it, i) => fill(wrap.children[i], it, k));
        (el._callsShown = el._callsShown || []).push(k === "unres" ? "stripe" : k);
        LeashCalls.reveal(el, k === "unres" ? "stripe" : k);
        if (animate) await sleep(k === "hist" ? 900 : 500);
      }
      el._callsDone = true;
      LeashCalls.reveal(el);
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
      if ((e.key === "e" || e.key === "E") && S.verify && S.step === 2 && (allCalls().length || S.callsView === "prod")) { callsDrawer(); return true; }
      if ((e.key === "p" || e.key === "P") && S.step === 2) {
        const el = [...document.querySelectorAll("#screens .check")].pop();
        if (el && el.querySelector(".scalls")) { setCallsView(el, S.callsView === "prod" ? "demo" : "prod"); return true; }
      }
      if ((e.key === "h" || e.key === "H") && S.verify && S.step === 2) {
        const it = (S.verify.merchants || []).find((x) => x.slug && x.your_history);
        if (it) { historyDrawer(it); return true; }
      }
      return false;
    },
    keys: () => [["Enter", "review rules"], ["H", "your history"], ["M", "see merchant"], ...(allCalls().length ? [["E", "Stripe calls"], ["P", "demo / production"]] : []), ["←", "back"]],
  });
})();
