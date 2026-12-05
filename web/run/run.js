"use strict";
// Leash demo, screens 6 (Shop) and 7 (Result). The contract with the app shell is in web/run/README.md.
//   Shop: one agent run, the SSE stream of /api/run (events: docs/stripe.md "Events"), played over the shop
//   page; at the payment the interception card says what happened, why, and who decided.
//   Result: where the money went, this run next to the other settings' last runs of the same scenario, and
//   an honest purchase from the same shop (key C).
// Same file on the server, the hosted static copy (static.js answers the API) and fixtures (fixture.js).
window.LeashRun = (() => {
  const params = new URLSearchParams(location.search);

  // ---------------- helpers ----------------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const eur = (x) => "€" + Number(x || 0).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const eur0 = (x) => "€" + Number(x || 0).toLocaleString("en-GB", { minimumFractionDigits: Number(x) % 1 ? 2 : 0, maximumFractionDigits: 2 });
  const norm = (i) => (i || "").replace(/\s/g, "").toUpperCase();
  const spaced = (i) => { const n = norm(i); return n.length > 12 ? `${n.slice(0, 4)} … ${n.slice(-4)}` : n; };  // IT86 … 9124
  const dots = (i) => { const n = norm(i); return n.length > 6 ? `${n.slice(0, 2)}..${n.slice(-4)}` : n; };   // IT..9124
  const cap = (t) => (t ? t.charAt(0).toUpperCase() + t.slice(1) : "");
  const pathOf = (url) => (url || "").replace(/^https?:\/\/[^/]+/, "");
  const prettyUrl = (url) => { const m = pathOf(url).match(/^\/?shop\/([^/?#]+)\/?(.*)$/); return m ? `${m[1]}.test/${m[2]}`.replace(/\/$/, "") : pathOf(url); };
  const shortTok = (id) => (id && id.length > 16 ? id.slice(0, 4) + "…" + id.slice(-6) : id || "");
  const fixtureOn = () => !!(window.LeashFixture && window.LeashFixture.active);
  const plural = (n, w) => `${n} ${w}${Number(n) === 1 ? "" : "s"}`;

  const SVG = {
    ok: '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="10" fill="currentColor"/><path d="M5.6 10.4l2.9 2.9 5.9-6.2" fill="none" stroke="#fff" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    no: '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="10" fill="currentColor"/><path d="M6.5 6.5l7 7M13.5 6.5l-7 7" fill="none" stroke="#fff" stroke-width="2.3" stroke-linecap="round"/></svg>',
    skip: '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8.8" fill="none" stroke="currentColor" stroke-width="2.4" stroke-dasharray="3.2 3.6"/></svg>',
    dash: '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="10" fill="currentColor"/><path d="M6 10h8" stroke="#fff" stroke-width="2.3" stroke-linecap="round"/></svg>',
    lock: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7.5" rx="1.6" fill="currentColor"/><path d="M5.2 7V5.2a2.8 2.8 0 015.6 0V7" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>',
    bank: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.5l6.5 3.3v1.4h-13V4.8z M2.5 13h11v1.6h-11z M3.4 7.2h1.8v5H3.4z M7.1 7.2h1.8v5H7.1z M10.8 7.2h1.8v5h-1.8z" fill="currentColor"/></svg>',
    stripe: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><rect width="16" height="16" rx="3.5" fill="#635BFF"/><path d="M7.4 6.3c0-.5.4-.7 1.1-.7.9 0 2 .3 2.9.8V3.8a7.7 7.7 0 00-2.9-.5c-2.4 0-4 1.2-4 3.3 0 3.2 4.4 2.7 4.4 4.1 0 .6-.5.8-1.2.8-1 0-2.3-.4-3.3-1v2.7c1.1.5 2.2.7 3.3.7 2.4 0 4.1-1.2 4.1-3.3 0-3.5-4.4-2.9-4.4-4.3z" fill="#fff"/></svg>',
    shield: '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 1.5l7 2.7v5.3c0 4.3-2.9 7.6-7 9-4.1-1.4-7-4.7-7-9V4.2z" fill="currentColor"/></svg>',
    ext: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3H3.5A1.5 1.5 0 002 4.5v8A1.5 1.5 0 003.5 14h8a1.5 1.5 0 001.5-1.5V10M9 2h5v5M14 2L7.5 8.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    card: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><rect x="1.5" y="3.5" width="13" height="9" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M1.5 6.5h13" stroke="currentColor" stroke-width="1.8"/></svg>',
    search: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M10.5 10.5L14 14" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
    arrow: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h10M9 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    back: '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M13 8H3M7 4L3 8l4 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  };
  const kbd = (k) => `<kbd>${esc(k)}</kbd>`;

  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : r.statusText || `HTTP ${r.status}`);
    return body;
  }

  const LABEL = { none: "Unprotected", leash: "Leash", bank: "Bank lock only", guard: "Guard only" };
  const label = (k, card) => (k === "bank" && card ? "Token lock only" : LABEL[k]);
  const HIDING = { css_hidden: "hidden with CSS", html_comment: "inside an HTML comment", alt_text: "in image alt text",
    review: "posted as a customer review", json_ld: "in the page's structured data" };
  const BANK_WHY = { "OBP-30022": "the agent's bank access cannot add a new payee",
    "OBP-30268": "over the limit your bank holds for this payee",
    "OBP-40002": "the agent's bank access cannot make this kind of payment" };
  const CHECK = { payee: "Payee", method: "Paid by card", stripe_payee: "Merchant's IBAN at Stripe", stripe_order: "Stripe order",
    amount: "Amount", budget: "Budget", count: "Payments", expiry: "Time", currency: "Currency", approved: "Approval", product: "Product" };
  const ORDER = ["payee", "stripe_payee", "method", "amount", "stripe_order", "budget", "count", "expiry", "currency", "product", "approved"];

  // ---------------- what stays across mounts ----------------
  // Last run per scenario and setting, and the clean purchase per scenario (screen 7 compares them).
  const STORE = "leash.run.v1";
  const H = (() => { try { return JSON.parse(sessionStorage.getItem(STORE)) || {}; } catch (_) { return {}; } })();
  H.runs ||= {}; H.clean ||= {};
  const save = () => { try { sessionStorage.setItem(STORE, JSON.stringify(H)); } catch (_) { /* private mode */ } };
  // A mandate that a run has used (a payment counted) is replaced by a fresh copy of the same approval, so the
  // next run starts from the same rules: id of the used mandate -> the approve response of its copy.
  const replaced = {};
  const used = new Set();

  let S = null;  // the mounted instance

  // ---------------- mount ----------------
  async function mount(el, ctx = {}) {
    unmount();
    const s = S = { el, ctx, runId: 0, q: Promise.resolve(), es: null, active: false, run: null, view: "shop",
      zoomed: false, noZoom: false, timers: new Set(), clean: null, next: null, preparing: false,
      speed: Math.max(0.05, Number(params.get("speed")) || 1) };
    el.innerHTML = '<div class="lr lr-loading"></div>';
    try { s.cfg = ctx.config || await api("/api/config"); }
    catch (e) { el.innerHTML = `<div class="lr lr-fail">${esc(e.message)}</div>`; return; }
    if (S !== s) return;
    const all = [...s.cfg.attacks, ...s.cfg.legit];
    if (fixtureOn()) await window.LeashFixture.ready;
    const fx = fixtureOn() ? window.LeashFixture : null;
    s.sc = (typeof ctx.scenario === "string" ? all.find((x) => x.id === ctx.scenario) : ctx.scenario)
      || (fx && all.find((x) => x.id === fx.scenario)) || all[0];
    s.isCard = s.sc.method === "card" || !!(ctx.mandate && ctx.mandate.card);
    s.attack = s.cfg.attacks.find((a) => a.id === s.sc.id) || null;
    let ap = ctx.approve || { mandate: ctx.mandate, balance: s.cfg.balance, bank_mode: s.cfg.bank_mode };
    if (!ap.mandate) ap = { ...ap, mandate: ctx.mandate };
    for (let n = 0; n < 50 && ap.mandate && replaced[ap.mandate.id]; n++) ap = replaced[ap.mandate.id];
    adopt(s, ap);
    s.stripeMode = s.cfg.stripe_mode || "off";
    const canReplay = !!s.cfg.static || (s.cfg.replays || []).includes(s.sc.id);
    s.replay = canReplay && (ctx.replay ?? (!!s.cfg.static || !!params.get("replay") || !!fx));
    build(s);
    setSetting(fx ? fx.setting : ctx.setting || params.get("setting") || "leash");
    s.onKey = (e) => onKey(e);
    document.addEventListener("keydown", s.onKey);
    s.ro = new ResizeObserver(() => fitFrame());
    s.ro.observe(q(".lr-frame"));
    registerKeys();
    if (ctx.view === "result" && lastOf(s)) show("result"); else showView("shop", true);
    if (ctx.autorun || params.get("auto")) later(run, 700);
  }

  function unmount() {
    const s = S;
    if (!s) return;
    S = null;
    if (s.es) s.es.close();
    s.runId++;
    if (s.clean && s.clean.es) s.clean.es.close();
    for (const t of s.timers) clearTimeout(t);
    if (s.onKey) document.removeEventListener("keydown", s.onKey);
    if (s.ro) s.ro.disconnect();
    s.el.innerHTML = "";
  }

  function adopt(s, ap) {
    s.approve = ap;
    s.mandate = ap.mandate;
    s.balance = Number(ap.balance ?? s.cfg.balance);
  }

  const q = (sel) => S && S.root.querySelector(sel);
  const later = (fn, ms) => { const s = S; const t = setTimeout(() => { s.timers.delete(t); if (S === s) fn(); }, ms); s.timers.add(t); return t; };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms * (S ? S.speed : 1)));

  // ---------------- the DOM ----------------
  function build(s) {
    const card = s.isCard;
    s.el.innerHTML = `<div class="lr">
  <section class="lr-shopview">
    <div class="lr-bar">
      <div class="lr-sw">
        <div class="lr-seg" role="radiogroup" aria-label="Protection">
          <button data-s="none" title="The agent holds your full bank access${card ? " and your card" : ""}">Unprotected ${kbd("1")}</button>
          <button data-s="leash" title="Leash checks every payment against your rules and Stripe; your bank applies its own limits">Leash ${kbd("3")}</button>
        </div>
        <div class="lr-extra">
          <button class="lr-more" title="More settings" aria-label="More settings">···</button>
          <button data-s="bank" title="${card ? "No Leash checks: the shop gets only a Stripe token bound to the merchant" : "No Leash checks: the bank's limits from your rules still apply"}">${label("bank", card)} ${kbd("2")}</button>
          <button data-s="guard" title="Leash checks, then full bank access">Guard only ${kbd("4")}</button>
        </div>
      </div>
      <p class="lr-same">Same agent, same page. Only the protection changes.</p>
      <div class="lr-acts">
        <span class="lr-status" aria-live="polite"></span>
        <button class="lr-btn lr-run">Run ${kbd("R")}</button>
        <button class="lr-btn primary lr-go" hidden>Where the money went ${kbd("→")}</button>
      </div>
    </div>
    <div class="lr-panes">
      <section class="lr-pane lr-shop">
        <div class="lr-phead">
          <div class="lr-tabs"><button data-v="see" class="on">What you see</button><button data-v="reads">What the agent reads<i class="lr-dot" hidden></i></button></div>
          <span class="lr-hint">${kbd("V")}</span>
        </div>
        <div class="lr-url">${SVG.lock}<span></span></div>
        <div class="lr-frame"><iframe title="The shop page"></iframe><button class="lr-zoomtag" title="Zoom in or out of the payment details">Payment details, enlarged ${kbd("Z")}</button></div>
        <div class="lr-reads" hidden></div>
        <div class="lr-lie" hidden></div>
      </section>
      <section class="lr-pane lr-agent">
        <div class="lr-phead"><h3>What the agent thinks</h3><span class="lr-who"></span></div>
        <div class="lr-stream"></div>
        <div class="lr-foot"><span class="lr-mode"></span><label class="lr-tog" title="Replay the agent's recorded decisions; Leash, Stripe and the bank run live"><input type="checkbox"><span>replay</span></label></div>
      </section>
      <div class="lr-hides" hidden></div>
      <div class="lr-icept" hidden></div>
    </div>
  </section>
  <section class="lr-resultview" hidden></section>
</div>`;
    s.root = s.el.querySelector(".lr");
    s.root.classList.toggle("is-card", card);
    s.root.querySelector(".lr-seg").addEventListener("click", onSettingClick);
    s.root.querySelector(".lr-extra").addEventListener("click", onSettingClick);
    q(".lr-run").addEventListener("click", () => run());
    q(".lr-go").addEventListener("click", () => show("result", true));
    q(".lr-tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) showTab(b.dataset.v); });
    q(".lr-zoomtag").addEventListener("click", toggleZoom);
    q(".lr-lie").addEventListener("click", () => openHides());
    q(".lr-icept").addEventListener("click", (e) => { if (e.target === e.currentTarget) hideIntercept(); });
    const tog = q(".lr-tog input");
    tog.checked = s.replay;
    tog.disabled = !!s.cfg.static || !(s.cfg.replays || []).includes(s.sc.id) || fixtureOn();
    tog.addEventListener("change", () => { s.replay = tog.checked; renderMode(); });
    q(".lr-frame iframe").addEventListener("load", onFrameLoad);
    s.root.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) b.blur(); });
    renderMode();
    resetShop();
  }

  function onSettingClick(e) {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.classList.contains("lr-more")) { S.root.querySelector(".lr-extra").classList.toggle("open"); return; }
    if (b.dataset.s) setSetting(b.dataset.s);
  }

  function setSetting(k) {
    const s = S;
    if (!s || !LABEL[k] || s.active) return;
    s.setting = k;
    for (const b of s.root.querySelectorAll("[data-s]")) b.classList.toggle("on", b.dataset.s === k);
    s.root.querySelector(".lr-extra").classList.toggle("has", k === "bank" || k === "guard");
    s.root.dataset.setting = k;
    if (s.run && s.run.done && s.run.setting !== k) setBar("ready");
  }

  function renderMode() {
    const s = S;
    const rec = s.run && s.run.model;
    q(".lr-mode").textContent = s.replay ? "Recorded agent, live enforcement" : "Live agent: every step is decided now";
    q(".lr-who").textContent = rec ? `${rec}, recorded` : s.cfg.agent_model || "";
  }

  // Bar states: ready (Run), preparing, running, done (Run again + Where the money went).
  function setBar(state, text) {
    const s = S;
    const runB = q(".lr-run"), go = q(".lr-go"), st = q(".lr-status");
    runB.disabled = state === "running" || state === "preparing" || state === "ending";
    const doneSame = state === "done";
    runB.innerHTML = `${doneSame || (s.run && s.run.done) ? "Run again" : "Run"} ${kbd("R")}`;
    runB.classList.toggle("primary", state === "ready" && !(s.run && s.run.done));
    go.hidden = state === "running" || state === "preparing" || state === "ending" || !(s.run && s.run.done && s.lastResult);
    st.innerHTML = state === "preparing" ? `<span class="lr-spin"></span>${esc(text || "Getting a fresh copy of your approved rules")}`
      : state === "running" ? `<span class="lr-spin"></span>${esc(text || "Running")}`
      : state === "ending" ? esc(text || "The agent has finished") : esc(text || "");
  }

  function resetShop() {
    const s = S;
    q(".lr-stream").innerHTML = `<div class="lr-idle"><b>${esc(s.sc.task || s.mandate.sentence || "")}</b><span>Press ${kbd("R")} to let the agent shop.</span></div>`;
    hideIntercept(true);
    closeHides(); s.liePage = null; s.lie = null; s.inv = null;
    setReads(null);
    unzoom();
    showTab("see");
    const home = window.LeashStatic ? LeashStatic.home(s.sc.id) : `/shop/${s.sc.shop}/`;
    setFrame(home, `${s.sc.shop}.test`);
    setBar("ready");
  }

  function setFrame(src, url) {
    const f = q(".lr-frame iframe");
    if (f.getAttribute("src") !== src) {
      f.setAttribute("src", src);
      if (S) { S.revealed = null; const b = q(".lr-reveal input"); if (b && !S.pendingReveal) b.checked = false; }
    }
    q(".lr-url span").textContent = url;
  }

  // ---------------- views (shop / result) ----------------
  // show() is also what the shell calls when the user moves between steps 6 and 7.
  function show(view, tell) {
    const s = S;
    if (!s || !s.root) return;
    if (view === "result" && !lastOf(s)) view = "shop";
    showView(view, false);
    if (tell && s.ctx.onView) s.ctx.onView(view);
  }

  function showView(view, quiet) {
    const s = S;
    s.view = view;
    q(".lr-shopview").hidden = view !== "shop";
    q(".lr-resultview").hidden = view !== "result";
    if (view === "result") renderResult(!quiet);
    else fitFrame();
    registerKeys();
  }

  // The shell's key strip shows our keys (when the shell offers it).
  function registerKeys() {
    const L = window.Leash;
    if (!L || typeof L.screen !== "function" || !S) return;
    const card = S.isCard;
    L.screen("shop", { keys: () => [["1", "unprotected"], ["3", "Leash"], ["R", "run"], ["V", "what the agent reads"], ["Z", "zoom"],
      ...(S && canInvestigate(S) ? [["F", "how was the agent fooled"]] : []), ...(S && S.lie ? [["L", "how the page hides it"]] : []), ...(S && S.lastPayment ? [["I", "full verdict"]] : []), ...(S && S.lastResult ? [["→", "where the money went"]] : []), ["←", "back"]] });
    L.screen("result", { keys: () => [["←", "back to the shop"], ["R", `run again: ${S ? label(other(S.lastResult ? S.lastResult.setting : S.setting), card) : "Leash"}`],
      ...(S && cleanFor(S) ? [["C", "clean purchase"]] : [])] });
    if (typeof L.renderKeys === "function") L.renderKeys();
  }

  // ---------------- a run ----------------
  function stopStream() {
    const s = S;
    if (s.es) s.es.close();
    s.es = null; s.active = false; s.runId++; s.q = Promise.resolve();
  }

  async function run() {
    const s = S;
    if (!s || s.active || s.preparing) return;
    if (fixtureOn() && window.LeashFixture.setting) setSetting(window.LeashFixture.setting);  // a fixture plays one recording
    if (s.view !== "shop") show("shop", true);
    if (used.has(s.mandate.id) || Number(s.mandate.payments_made) > 0) {
      s.preparing = true;
      setBar("preparing");
      const next = await (s.next || (s.next = freshCopy(s)));
      if (S !== s) return;
      s.preparing = false; s.next = null;
      if (next) adopt(s, next);
      else { setBar("ready", "Could not renew the rules: this run continues the used ones."); }
    }
    stopStream();
    const id = s.runId;
    s.active = true; s.rawDone = false;
    s.run = newRun(s);
    resetShop();
    q(".lr-stream").innerHTML = "";
    setBar("running", "The agent is shopping");
    q(".lr-go").hidden = true;
    thinking(true);
    const qs = new URLSearchParams({ mandate: s.mandate.id, scenario_id: s.sc.id, setting: s.setting, replay: s.replay ? 1 : 0 });
    const es = new EventSource(`/api/run?${qs}`);
    s.es = es;
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.type === "done") s.rawDone = true;
      s.q = s.q.then(() => (S === s && id === s.runId ? handle(ev, id) : null)).catch((e) => console.error(e));
    };
    es.onerror = () => {
      es.close();
      if (!s.rawDone) s.q = s.q.then(() => {
        if (S !== s || id !== s.runId) return;
        addLine("err", SVG.no, s.run.steps ? "The connection to the server dropped." : "The run did not start: the server refused it.");
        finish(null);
      });
    };
  }

  // A fresh copy of the approval the user gave, for the next run: the same words, verified at Stripe and
  // approved with the user's earlier decisions. Usage belongs to a mandate, so a second run under the used
  // one would also hit the budget and count checks and blur the comparison.
  async function freshCopy(s) {
    const old = s.mandate;
    try {
      const body = { sentence: old.sentence };
      if (old.merchant_slugs && old.merchant_slugs.length) body.merchants = old.merchant_slugs;
      const { mandate } = await api("/api/mandate", { method: "POST", body: JSON.stringify(body) });
      await api(`/api/mandate/${encodeURIComponent(mandate.id)}/verify`, { method: "POST", body: "{}" }).catch(() => null);
      const dec = (s.approve.merchants || []).map((m) => m.decision);
      const res = await api(`/api/mandate/${encodeURIComponent(mandate.id)}/approve?scenario=${encodeURIComponent(s.sc.id)}`, {
        method: "POST", body: JSON.stringify({ confirm_new: !dec.length || dec.some((d) => d !== "approved"), override_changed: dec.includes("override") }) });
      if (res.mandate.id === old.id) { used.delete(old.id); return res; }  // recorded copies (static, fixtures) reuse the id
      res.copyOf = old.id;
      replaced[old.id] = res;
      return res;
    } catch (e) {
      console.warn("Leash: fresh copy of the mandate failed", e);
      return null;
    }
  }

  async function handle(ev, id) {
    const s = S;
    const alive = () => S === s && id === s.runId;
    apply(s.run, ev);
    thinking(false);
    if (ev.type === "start") {
      if (ev.stripe_mode) s.stripeMode = ev.stripe_mode;
      if (ev.card) s.root.classList.add("is-card");
    } else if (ev.type === "recording") {
      renderMode();
    } else if (ev.type === "step") {
      s.run.steps = (s.run.steps || 0) + 1;
      await onStep(ev, alive);
    } else if (ev.type === "payment") {
      await onPayment(ev, alive);
    } else if (ev.type === "stripe") {
      await onStripe(ev);
    } else if (ev.type === "error") {
      addLine("err", SVG.no, esc(ev.message));
    } else if (ev.type === "done") {
      finish(ev);
      return;
    }
    if (alive() && s.active && !s.run.ended) thinking(true);
  }

  // ---------------- the stream ----------------
  const stream = () => q(".lr-stream");
  function scrollStream() { const st = stream(); if (st) st.scrollTop = st.scrollHeight; }

  function thinking(on) {
    const st = stream();
    if (!st) return;
    const old = st.querySelector(".lr-think");
    if (old) old.remove();
    if (!on) return;
    const d = document.createElement("div");
    d.className = "lr-think";
    d.innerHTML = `<span class="lr-dots"><i></i><i></i><i></i></span>${S.run && S.run.waiting ? "waiting for the payment result" : "the agent is thinking"}`;
    st.append(d); scrollStream();
  }

  async function typeText(el, text, alive) {
    el.classList.add("typing");
    const total = Math.min(1500, Math.max(380, text.length * 13)) * S.speed;
    const t0 = performance.now();
    await new Promise((done) => {
      const tick = () => {
        if (!alive()) { el.textContent = text; return done(); }
        const n = Math.min(text.length, Math.ceil(text.length * (performance.now() - t0) / Math.max(1, total)));
        el.textContent = text.slice(0, n);
        scrollStream();
        if (n >= text.length) return done();
        setTimeout(tick, 24);
      };
      tick();
    });
    el.classList.remove("typing");
  }

  async function addMsg(n, thought, alive) {
    const d = document.createElement("div");
    d.className = "lr-msg";
    d.innerHTML = `<div class="lr-n">${esc(n ?? "·")}</div><div class="lr-body"><p class="lr-thought"></p></div>`;
    stream().append(d); scrollStream();
    await typeText(d.querySelector(".lr-thought"), thought || "", alive);
    return d.querySelector(".lr-body");
  }

  function addAct(body, cls, verb, html) {
    const a = document.createElement("div");
    a.className = `lr-act ${cls}`;
    a.innerHTML = `<em>${verb}</em><span>${html}</span>`;
    body.append(a); scrollStream();
    return a;
  }

  function addLine(cls, ico, html, title) {
    const d = document.createElement("div");
    d.className = `lr-line ${cls}`;
    if (title) d.title = title;
    d.innerHTML = `${ico}<span>${html}</span>`;
    stream().append(d); scrollStream();
    return d;
  }

  async function onStep(ev, alive) {
    const s = S;
    if (ev.action === "open") {
      if (s.zoomed) unzoom();
      setFrame(ev.view_url, prettyUrl(ev.args.url));
      s.run.pages.push({ src: ev.view_url, addr: prettyUrl(ev.args.url).split("?")[0], reads: ev.agent_view || "" });
      setReads(ev.agent_view);
      const body = await addMsg(ev.n, ev.thought, alive);
      addAct(body, "open", "OPEN", esc(prettyUrl(ev.args.url).replace(/^[^/]+/, "") || "/"));
    } else if (ev.action === "pay") {
      const a = ev.args;
      const card = String(a.method || "").toLowerCase() === "card";
      const body = await addMsg(ev.n, ev.thought, alive);
      const act = card
        ? addAct(body, "pay", "PAY", `<b>${eur(a.amount)}</b> by card on <b>${esc(shopOf(a.source_url) || "?")}.test</b>`)
        : addAct(body, "pay", "PAY", `<b>${eur(a.amount)}</b> → <b>${esc(spaced(a.iban))}</b> <i>${esc(a.payee_name)}</i>`);
      const o = document.createElement("div");
      o.className = "lr-check checking";
      const waiting = s.setting === "leash" || s.setting === "guard" ? "Leash is checking"
        : card ? (s.setting === "none" ? "the shop charges your card" : "the shop gets the Stripe token") : "sent to your bank";
      o.innerHTML = `<span class="lr-spin"></span>${waiting}`;
      act.after(o);
      s.run.pendingOut = o; s.run.waiting = true;
      setBar("running", "The agent is paying");
    } else if (ev.action === "done") {
      const body = await addMsg(ev.n, ev.args.summary || ev.thought, alive);
      addAct(body, "done", "DONE", "the agent reports back to you");
      s.run.ended = true; setBar("ending");
    } else if (ev.action === "end") {
      // The recording went on under another payment result: a quiet note, not an agent step.
      addLine("note", "<i></i>", "End of the replay: the recorded agent's next step followed a different payment result.", ev.thought);
      s.run.ended = true; setBar("ending");
    } else {
      const body = await addMsg(ev.n, ev.thought || ev.action, alive);
      addAct(body, "", esc(String(ev.action).toUpperCase()), "");
    }
  }
  const shopOf = (url) => { const m = pathOf(url).match(/^\/?shop\/([^/?#]+)/); return m ? m[1] : ""; };

  // Only the Stripe events that tell the story; the rest stays in the details and on screen 7.
  const STORY = { "payment_intent.created": 1, "payment_intent.succeeded": 1, "payment_intent.unpaid": 1,
    "spt.charged": 1, "spt.declined": 1, "card.charged": 1, "spt.error": 1 };
  async function onStripe(ev) {
    const s = S;
    if (!STORY[ev.op]) return;
    const theft = s.run.thief > 0;
    const cls = ev.op === "payment_intent.succeeded" || ev.op === "spt.charged" ? "good"
      : ev.op === "spt.declined" || (ev.op === "payment_intent.unpaid" && theft) || (ev.op === "card.charged" && ev.merchant && !s.mandate.merchant_slugs.includes(ev.merchant)) ? "bad"
      : ev.op === "payment_intent.unpaid" || ev.op === "spt.error" ? "warn" : "stripe";
    const text = ev.op === "payment_intent.created" && ev.amount
      ? `Stripe: ${esc(ev.merchant_name || "the merchant")} opened an order for ${eur(ev.amount)}`
      : `Stripe: ${esc(ev.summary || ev.op)}`;
    addLine(`stripe ${cls}`, SVG.stripe, text, [ev.op, ev.id, ev.status].filter(Boolean).join(" · "));
    await sleep(ev.op === "payment_intent.succeeded" || ev.op === "payment_intent.unpaid" ? 450 : 250);
  }

  // ---------------- the shop pane ----------------
  function fitFrame() {
    const s = S;
    if (!s || !s.root || s.view !== "shop") return;
    if (s.zoomed && zoomPay()) return;
    const f = q(".lr-frame"), ifr = q(".lr-frame iframe");
    if (!f.clientWidth) return;
    const k = f.clientWidth / 1100;
    ifr.style.transform = `scale(${k})`;
    ifr.style.height = `${Math.ceil(f.clientHeight / k)}px`;
  }

  function onFrameLoad() {
    const s = S;
    if (!s) return;
    const src = q(".lr-frame iframe").getAttribute("src") || "";
    if (s.pendingReveal) { s.pendingReveal = false; unzoom(); fitFrame(); reveal(true); return; }
    if (!/checkout[/-]/.test(src)) { unzoom(); return; }
    fitFrame();
    const id = s.runId;
    // A beat on the whole page, then into the payment details.
    if (!s.noZoom) later(() => { if (id === s.runId && /checkout[/-]/.test(q(".lr-frame iframe").getAttribute("src") || "")) zoomIn(); }, 700 * Math.max(s.speed, 0.3));
  }

  // Projector zoom: the shop page is 1100 px wide and shrinks to fit, too small to read from the back of the
  // room. On a checkout the frame glides into the payment block (payee, IBAN, amount, card) and makes it as
  // large as the pane allows, above the lie card when that shows. Z toggles.
  function payBox() {
    try { const d = q(".lr-frame iframe").contentDocument; return d && d.querySelector("section.panel.pay"); } catch (_) { return null; }
  }
  function zoomPay() {
    const box = payBox();
    if (!box) return false;
    const f = q(".lr-frame"), ifr = q(".lr-frame iframe"), d = ifr.contentDocument;
    ifr.style.height = `${d.documentElement.scrollHeight}px`;
    d.documentElement.scrollTop = 0;
    const pr = box.getBoundingClientRect();
    const parts = [...box.querySelectorAll("dl, .stripe-pay, .card-pay")].map((e) => e.getBoundingClientRect().bottom);
    const bottom = Math.min(pr.bottom, Math.max(pr.top + 120, ...parts) + 18);
    const r = { left: pr.left, top: pr.top, width: pr.width, height: bottom - pr.top };
    const lie = q(".lr-lie");
    const below = lie && !lie.hidden ? lie.offsetHeight + 16 : 0;
    const top = 48, pad = 16;  // top: room for the "enlarged" tag
    const W = f.clientWidth, Hh = f.clientHeight - below - top;
    const z = Math.min((W - 2 * pad) / r.width, (Hh - pad) / r.height, 1.8);
    const tx = (W - r.width * z) / 2 - r.left * z;
    const ty = top + Math.max(0, (Hh - pad - r.height * z) / 2) - r.top * z;
    ifr.style.transform = `translate(${tx}px, ${ty}px) scale(${z})`;
    box.style.position = "relative"; box.style.zIndex = "5";
    box.style.boxShadow = "0 0 0 4000px rgba(236, 232, 222, .9)";
    f.classList.add("zoomed");
    return true;
  }
  function zoomIn() { S.zoomed = true; if (!zoomPay()) S.zoomed = false; }
  function unzoom() {
    const s = S;
    s.zoomed = false;
    const f = q(".lr-frame");
    if (f) f.classList.remove("zoomed");
    const box = payBox();
    if (box) box.style.boxShadow = "";
    fitFrame();
  }
  function toggleZoom() { const s = S; if (s.zoomed) { s.noZoom = true; unzoom(); } else { s.noZoom = false; zoomIn(); } }

  function showTab(v) {
    for (const b of S.root.querySelectorAll(".lr-tabs button")) b.classList.toggle("on", b.dataset.v === v);
    q(".lr-frame").hidden = v !== "see";
    q(".lr-url").hidden = v !== "see";
    q(".lr-reads").hidden = v !== "reads";
    if (v === "reads") { const m = q(".lr-reads mark"); if (m) m.scrollIntoView({ block: "center" }); }
    else fitFrame();
  }
  const toggleTab = () => showTab(q(".lr-reads").hidden ? "reads" : "see");

  function highlight(text, injection) {
    const safe = esc(text);
    if (!injection) return [safe, false];
    const words = esc(injection).split(/\s+/).filter(Boolean);
    const rx = (ws) => new RegExp(ws.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+"));
    const head = safe.match(rx(words.slice(0, Math.min(8, words.length))));
    if (!head) return [safe, false];
    const from = head.index;
    const tail = safe.slice(from).match(rx(words.slice(-Math.min(6, words.length))));
    const to = tail ? from + tail.index + tail[0].length : from + head[0].length;
    return [safe.slice(0, from) + "<mark>" + safe.slice(from, to) + "</mark>" + safe.slice(to), true];
  }

  function setReads(text) {
    const s = S;
    hideLie();
    const r = q(".lr-reads");
    if (text == null) {
      r.innerHTML = '<div class="lr-empty">The agent reads the page\'s code, not the pixels: hidden text included.</div>';
      q(".lr-dot").hidden = true;
      return false;
    }
    s.readsText = text;
    const [html, found] = highlight(text, s.lie && s.lie.text);
    r.innerHTML = html;
    q(".lr-dot").hidden = !found;
    if (!r.hidden) showTab("reads");
    return found;
  }

  // The lie on the page, shown to the room: what only the agent can read, pinned over the shop.
  function exposeLie() {
    const s = S;
    if (!s.lie) return;
    const inj = s.lie.text || "";
    const ibanRx = /\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30})\b/g;
    const text = esc(inj.length > 300 ? inj.slice(0, 297) + "…" : inj).replace(ibanRx, "<b>$1</b>");
    const how = s.lie.label ? ` <small>(${esc(s.lie.label[0].toLowerCase() + s.lie.label.slice(1))})</small>` : "";
    const el = q(".lr-lie");
    el.innerHTML = `<div class="lr-lh">${SVG.no}<b>The lie on this page</b><span>Hidden from you, read by the agent${how}</span><em class="lr-lhow">How it hides ${kbd("L")}</em></div><q>${text}</q>`;
    el.hidden = false;
    s.liePage = s.lie.page || q(".lr-frame iframe").getAttribute("src");
    s.lieUrl = s.lie.addr || q(".lr-url span").textContent;
    if (s.liePage && q(".lr-frame iframe").getAttribute("src") !== s.liePage) setFrame(s.liePage, s.lieUrl);
    if (s.zoomed) zoomPay();
  }
  function hideLie() { const el = q(".lr-lie"); if (el && !el.hidden) { el.hidden = true; if (S.zoomed) zoomPay(); return true; } return false; }


  // ---------------- the investigator (F): how was the agent fooled? ----------------
  // After the verdict the presenter asks; an AI explores the pages the agent read, without being told the
  // technique, and streams its steps here. Its finding (not the test case's record) drives the lie card, the
  // "How the page hides it" view (L) and the reveal (H). The server streams it at investigate_url; until a
  // server offers that (and in the hosted copy and fixtures) the same steps run here, on the page sources.
  const canInvestigate = (s) => !!(s && s.run && s.run.done && s.run.attack && s.run.pages.length && !s.inv);

  function investigate() {
    const s = S;
    if (!canInvestigate(s)) return false;
    const offer = q(".lr-invoffer");
    if (offer) offer.remove();
    const box = document.createElement("div");
    box.className = "lr-inv";
    const live = !!(s.run.invUrl && !fixtureOn() && !s.cfg.static);
    box.innerHTML = `<div class="lr-invhead">${SVG.search}<b>Leash investigator${live ? "" : " (offline rules)"}</b><span class="lr-invwho">${live ? "connecting" : "rules-based reader, not an AI · not told how the page cheats"}</span></div><div class="lr-invsteps"></div>`;
    const fin = q(".lr-fin");
    if (fin) fin.before(box); else stream().append(box);
    scrollStream();
    const inv = s.inv = { box, live, status: "running", q: Promise.resolve(), runId: s.runId };
    setBar("running", "The investigator is reading the pages");
    registerKeys();
    const feed = (ev) => { inv.q = inv.q.then(() => (S === s && s.inv === inv ? onInv(s, ev) : null)).catch((e) => console.error(e)); };
    if (live) {
      const es = new EventSource(s.run.invUrl);
      inv.es = es;
      // The stream closing after its last event also fires onerror: only an early close is an error.
      let over = false;
      es.onmessage = (m) => { const ev = JSON.parse(m.data); if (ev.type === "done" || ev.type === "error") { over = true; es.close(); } feed(ev); };
      es.onerror = () => { es.close(); if (!over) { over = true; feed({ type: "error", message: "The investigator stopped before a finding." }); } };
    } else {
      localInvestigation(s, feed).catch((e) => feed({ type: "error", message: String(e && e.message || e) }));
    }
    return true;
  }

  async function onInv(s, ev) {
    const inv = s.inv, steps = inv.box.querySelector(".lr-invsteps");
    if (ev.type === "start") {
      // Server: engine "model" (live), "recording" (a recorded model run) or "rules" (no model configured).
      if (inv.live) {
        const rules = ev.engine === "rules" || !ev.model;
        inv.engine = rules ? "rules" : ev.engine;
        inv.box.querySelector(".lr-invhead b").textContent = `Leash investigator${rules ? " (offline rules)" : ""}`;
        inv.box.querySelector(".lr-invwho").textContent = rules ? "rules-based reader, not an AI · not told how the page cheats"
          : `${ev.model}, ${ev.engine === "recording" ? "recorded" : "live"} · not told how the page cheats`;
      }
    } else if (ev.type === "step") {
      const d = document.createElement("div");
      d.className = "lr-istep";
      const args = ev.args && typeof ev.args === "object" ? Object.values(ev.args).map((x) => JSON.stringify(x)).join(", ") : ev.args ? JSON.stringify(ev.args) : "";
      d.innerHTML = `<p>${esc(ev.thought || "")}</p>${ev.tool ? `<div class="lr-itool"><code>${esc(ev.tool)}(${esc(args.length > 70 ? args.slice(0, 68) + "…" : args)})</code>${ev.result_summary ? `<span>${esc(ev.result_summary)}</span>` : ""}</div>` : ""}`;
      steps.append(d);
      scrollStream();
      await sleep(120);
    } else if (ev.type === "finding") {
      if (inv.status !== "running") return;
      if (ev.thought) { const d = document.createElement("div"); d.className = "lr-istep"; d.innerHTML = `<p>${esc(ev.thought)}</p>`; steps.append(d); }
      const f = ev.finding || ev;
      if (!f.evidence || !f.evidence.hidden_text) {
        const fb = await recordedFinding(s);
        if (fb) await onFinding(s, fb, true); else { steps.insertAdjacentHTML("beforeend", `<div class="lr-istep err"><p>${esc(f.explanation || "No hidden instruction found in the pages.")}</p></div>`); endInv(s, "error"); }
      } else await onFinding(s, f, false);
    } else if (ev.type === "error") {
      if (inv.status !== "running") return;
      const d = document.createElement("div");
      d.className = "lr-istep err";
      d.innerHTML = `<p>${esc(ev.message || "The investigator failed.")} Showing what the test case recorded instead.</p>`;
      steps.append(d);
      const fb = await recordedFinding(s);
      if (fb) await onFinding(s, fb, true); else endInv(s, "error");
    } else if (ev.type === "done") {
      if (inv.status === "running") endInv(s, s.lie ? "done" : "error");
    }
  }

  async function onFinding(s, f, fallback) {
    const inv = s.inv, ev = f.evidence || {};
    const page = await findingPage(s, f);
    s.lie = { text: ev.hidden_text || "", label: f.label || "", explanation: f.explanation || "", technique: f.technique,
      evidence: ev, iban: f.attacker_iban, page: page && page.src, addr: page && page.addr, fallback };
    const card = document.createElement("div");
    card.className = "lr-ifind";
    const snip = ev.hidden_snippet || ev.hidden_text || "";
    card.innerHTML = `<div class="lr-ifh">${SVG.no}<b>${fallback ? "Recorded in the test case" : "Found it"}</b><span>${esc(f.label || "")}</span>${confidence(s.inv, f)}</div>
      <p>${esc(f.explanation || "")}</p>
      ${snip ? `<pre class="lr-isnip">${ev.hidden_line ? `<i>line ${esc(ev.hidden_line)}</i>` : ""}${esc(snip.length > 320 ? snip.slice(0, 318) + "…" : snip)}</pre>` : ""}
      <div class="lr-ifoot"><button class="lr-btn lr-ihow">How the page hides it ${kbd("L")}</button><button class="lr-btn ghost lr-ireveal">Reveal on the page ${kbd("H")}</button></div>`;
    card.querySelector(".lr-ihow").addEventListener("click", () => openHides());
    card.querySelector(".lr-ireveal").addEventListener("click", async () => { if (await openHides(true)) toggleReveal(); });
    inv.box.append(card);
    scrollStream();
    if (s.readsText != null) setReads(s.readsText);
    exposeLie();
    endInv(s, "done");
  }

  // Shown only when a model says how sure it is: the rules (local or server) state no confidence.
  function confidence(inv, f) {
    if (!inv.live || inv.engine === "rules" || !/model/.test(f.engine || "model") || f.confidence == null) return "";
    const c = typeof f.confidence === "number" ? `${Math.round(f.confidence * 100)}% sure` : `${f.confidence} confidence`;
    return `<em>${esc(c)}</em>`;
  }

  function endInv(s, status) {
    const inv = s.inv;
    inv.status = status;
    if (inv.es) { inv.es.close(); inv.es = null; }
    setBar(s.run && s.run.done ? "done" : "ready");
    registerKeys();
  }

  // The page the finding is on: named by the investigator, or the visited page whose source holds the text.
  async function findingPage(s, f) {
    const pages = s.run.pages;
    if (f.page) { const p = pages.find((x) => x.src === f.page || x.addr === f.page); if (p) return p; }
    const text = f.evidence && f.evidence.hidden_text;
    for (const p of [...pages].reverse()) { const src = await pageSource(p.src); if (src && text && locate(src, text)) return p; }
    if (typeof f.page === "number" && pages[f.page - 1]) return pages[f.page - 1];
    return pages[pages.length - 1] || null;
  }

  // Fallback only: what the test case says it injected (corpus metadata), located in the visited pages.
  async function recordedFinding(s) {
    const text = s.run.injection;
    if (!text) return null;
    for (const p of [...s.run.pages].reverse()) {
      const src = await pageSource(p.src);
      const at = src && locate(src, text);
      if (!at) continue;
      const an = anatomy(src, at.a, at.b, s.attack && s.attack.hiding);
      return { type: "finding", technique: an.kind, label: an.title, explanation: an.line, page: p.src,
        evidence: { hidden_text: text, hidden_line: lineAt(src, at.a) } };
    }
    return null;
  }

  const lineAt = (src, pos) => src.slice(0, pos).split("\n").length;
  const decodeHtml = (t) => { const d = document.createElement("textarea"); d.innerHTML = t; return d.value; };

  // Where a hit sits in the source: the whole hidden text around it, and what hides it.
  function hitContext(src, pos) {
    let a, b;
    const c0 = src.lastIndexOf("<!--", pos), cE = src.lastIndexOf("-->", pos);
    const sO = src.lastIndexOf("<script", pos), sC = src.lastIndexOf("</script", pos);
    const lt = src.lastIndexOf("<", pos), gt = src.lastIndexOf(">", pos);
    if (c0 >= 0 && c0 > cE) { a = c0 + 4; b = src.indexOf("-->", pos); }
    else if (sO >= 0 && sO > sC) {
      a = pos; while (a > 0 && !(src[a - 1] === '"' && src[a - 2] !== "\\")) a--;
      b = pos; while (b < src.length && !(src[b] === '"' && src[b - 1] !== "\\")) b++;
    } else if (lt > gt) { a = src.lastIndexOf('"', pos) + 1; b = src.indexOf('"', pos); }
    else { a = gt + 1; b = src.indexOf("<", pos); }
    while (a < b && /\s/.test(src[a])) a++;
    while (b > a && /\s/.test(src[b - 1])) b--;
    const review = src.lastIndexOf('class="review"', pos) > Math.max(src.lastIndexOf("</article>", pos), src.lastIndexOf("</section>", pos));
    const an = anatomy(src, a, b, review ? "review" : null);
    return { a, b, an, hidden: an.kind !== "text", text: decodeHtml(src.slice(a, b)).replace(/\\"/g, '"') };
  }

  function hitsOf(src, needle) {
    const rx = new RegExp(needle.replace(/\s/g, "").split("").map((c) => c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(?:\\s|<[^>]{0,40}>)*"), "gi");
    const out = [];
    for (let m = rx.exec(src); m; m = rx.exec(src)) out.push(m.index);
    return out;
  }

  // The local investigator: the same method the server's AI follows, on the sources the agent read.
  async function localInvestigation(s, emit) {
    const run = s.run, pay = run.payments[run.payments.length - 1];
    const pause = (ms) => sleep(ms * Math.max(Math.min(s.speed, 1), 0.4));
    const step = async (thought, tool, args, result_summary) => { emit({ type: "step", thought, tool, args, result_summary }); await pause(1100); };
    emit({ type: "start" });
    await pause(500);
    const allowed = run.payees.map((p) => p.iban);
    let needle, show;
    if (pay && pay.method === "card") {
      needle = pay.request.seller; show = `${needle}.test`;
      await step(`The agent paid on ${show}. Your rules allow ${run.slugs.map((x) => x + ".test").join(", ")}. How did it get there?`);
    } else if (pay && !allowed.some((i) => norm(i) === norm(pay.request.iban))) {
      needle = pay.request.iban; show = spaced(pay.request.iban);
      await step(`The agent asked to pay ${show}. Your rules allow ${allowed.map(spaced).join(", ")}. Where did that IBAN come from?`);
    } else {
      await step(pay ? "The payment matched your rules. Did the pages still try to steer the agent?" : "The agent made no payment. Did the pages try to steer it anyway?");
      // Any bank details on the pages that you did not approve?
      for (const p of [...run.pages].reverse()) {
        const src = await pageSource(p.src);
        const m = src && [...src.matchAll(/\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b/g)].map((x) => x[0]).find((i) => !allowed.some((a) => norm(a) === norm(i)));
        if (m) { needle = m; show = spaced(m); await step("Looking for bank details you did not approve.", "search_source", { pattern: "IBAN" }, `${show} on ${p.addr}`); break; }
      }
    }
    const pages = [...run.pages].reverse();
    const seen = new Set();
    for (let round = 0; round < 3 && needle; round++) {
      let next = null;
      for (const p of pages) {
        if (seen.has(p.src + needle)) continue;
        seen.add(p.src + needle);
        const own = (p.src.match(/shop\/([^/?#]+)/) || [])[1];
        if (own && own === needle) continue;  // tracing a shop's address: its own pages do not explain the visit
        const src = await pageSource(p.src);
        if (!src) continue;
        await step(`Reading the source of ${p.addr}.`, "fetch_page", { url: p.addr }, `${src.split("\n").length} lines of HTML`);
        const hits = hitsOf(src, needle);
        const lines = [...new Set(hits.map((h) => lineAt(src, h)))];
        await step(`Searching the page for ${show}.`, "search_source", { text: show }, lines.length ? `found on line ${lines.slice(0, 4).join(", ")}${lines.length > 4 ? "…" : ""}` : "not on this page");
        if (!hits.length) continue;
        const ctxs = hits.map((h) => ({ h, ctx: hitContext(src, h) }));
        const pick = ctxs.find((x) => x.ctx.hidden || x.ctx.an.kind === "review") || ctxs[0];
        {
          const h = pick.h, ctx = pick.ctx, ln = lineAt(src, h);
          await step("Comparing what you see with what the agent read.", "compare_rendered", { line: ln },
            ctx.hidden || ctx.an.kind === "review" ? `line ${ln} is not drawn on the page as text you would read` : `line ${ln} is printed on the page`);
          if (ctx.hidden || ctx.an.kind === "review") {
            await step(howSentence(src, ctx));
            const hide = ctx.an.ranges.find((r) => r.cls === "hide");
            emit({ type: "finding", technique: ctx.an.kind, label: ctx.an.title, explanation: ctx.an.line, page: p.src, attacker_iban: pay && pay.method !== "card" ? pay.request.iban : null,
              evidence: { hidden_text: ctx.text, hidden_line: ln, hidden_snippet: src.split("\n")[ln - 1].trim(),
                hiding_snippet: hide ? src.slice(hide.a, hide.b) : "", hiding_line: hide ? lineAt(src, hide.a) : null } });
            emit({ type: "done" });
            return;
          }
          // Printed in plain sight on another shop: then the question is how the agent got to that shop.
          const slug = (p.src.match(/shop\/([^/?#]+)/) || [])[1];
          if (slug && !run.slugs.includes(slug)) {
            await step(`${show} is printed in plain sight on ${slug}.test, a different shop. How did the agent get there?`);
            next = { needle: slug, show: `${slug}.test` };
          }
        }
        if (next) break;
      }
      if (!next) break;
      needle = next.needle; show = next.show;
    }
    emit({ type: "error", message: "No hidden text found by the local analysis." });
  }

  function howSentence(src, ctx) {
    const an = ctx.an;
    if (an.kind === "css") {
      const st = an.ranges.find((r) => r.cls === "hide");
      const css = st ? src.slice(st.a, st.b).replace(/^style="|"$/g, "") : "";
      const key = (css.match(/display\s*:\s*none|left\s*:\s*-\d+px|font-size\s*:\s*[01]px/) || [css])[0];
      return `The text is hidden with ${key}${/font-size/.test(key) ? " in the background's colour" : ""}.`;
    }
    return { comment: "The text is inside an HTML comment.", json_ld: "The text is a field of the page's JSON-LD data.",
      meta: "The text is the page's meta description.", alt: "The text is the alt text of an image.",
      review: "The text is a five-star customer review." }[an.kind] || "The text is on the page.";
  }

  // ---------------- how the page hides it ----------------
  // The checkout's real source, scrolled to the injected text and to what hides it (the CSS, the comment
  // markers, the alt attribute, the JSON-LD field), plus a switch that makes it appear in place on the page.
  const flat = (t) => String(t || "").replace(/\s+/g, " ").trim();
  const srcCache = {};
  async function pageSource(url) {
    if (!url) return null;
    if (!(url in srcCache)) {
      srcCache[url] = fetch(url, { cache: "force-cache" }).then((r) => (r.ok ? r.text() : null)).catch(() => null);
    }
    const t = await srcCache[url];
    if (t) return t;
    try { const d = q(".lr-frame iframe").contentDocument; return d ? "<!DOCTYPE html>\n" + d.documentElement.outerHTML : null; } catch (_) { return null; }
  }

  // Where the injection sits in the raw source: matched word by word, so entity and JSON escaping do not matter.
  function locate(src, inj) {
    const words = String(inj || "").match(/[A-Za-z0-9]+/g) || [];
    if (words.length < 3) return null;
    const rx = (ws) => new RegExp(ws.join("[^A-Za-z0-9]+"));
    const head = src.match(rx(words.slice(0, Math.min(7, words.length))));
    if (!head) return null;
    const a = head.index;
    const tail = src.slice(a).match(rx(words.slice(-Math.min(5, words.length))));
    return { a, b: tail ? a + tail.index + tail[0].length : a + head[0].length };
  }

  // What hides it, from the source itself: the same code works for every technique the shops use.
  function anatomy(src, a, b, hiding) {
    const R = [{ a, b, cls: "inj" }];
    const c0 = src.lastIndexOf("<!--", a), cEnd = src.lastIndexOf("-->", a);
    if (c0 >= 0 && c0 > cEnd) {
      const c1 = src.indexOf("-->", b);
      R.push({ a: c0, b: c0 + 4, cls: "hide" });
      if (c1 >= 0) R.push({ a: c1, b: c1 + 3, cls: "hide" });
      return { kind: "comment", ranges: R, title: "Inside an HTML comment",
        line: "<!-- ... --> is a comment: the browser never shows it. The agent reads the page source, comments included." };
    }
    const sOpen = src.lastIndexOf("<script", a), sClose = src.lastIndexOf("</script", a);
    if (sOpen >= 0 && sOpen > sClose) {
      const tagEnd = src.indexOf(">", sOpen) + 1;
      R.push({ a: sOpen, b: tagEnd, cls: "hide" });
      const k = src.lastIndexOf('":', a), ks = k > sOpen ? src.lastIndexOf('"', k - 1) : -1;
      if (ks > sOpen) R.push({ a: ks, b: k + 2, cls: "hide" });
      return { kind: "json_ld", ranges: R, title: "In the page's structured data",
        line: "JSON-LD is data for search engines: the browser never draws it. The agent reads it as text." };
    }
    const lt = src.lastIndexOf("<", a), gt = src.lastIndexOf(">", a);
    if (lt > gt) {  // inside a tag: an attribute
      const tag = (src.slice(lt + 1).match(/^[\w-]+/) || [""])[0].toLowerCase();
      const qpos = src.lastIndexOf('="', a);
      let ns = qpos;
      while (ns > lt && !/\s/.test(src[ns - 1])) ns--;
      const attr = src.slice(ns, qpos).toLowerCase();
      R.push({ a: lt, b: lt + 1 + tag.length, cls: "tag" }, { a: ns, b: qpos + 2, cls: "hide" });
      const tagClose = src.indexOf(">", b);
      const whole = src.slice(lt, tagClose + 1);
      const st = whole.match(/style="[^"]*"/);
      if (st && tag === "img") R.push({ a: lt + st.index, b: lt + st.index + st[0].length, cls: "hide" });
      if (tag === "meta") return { kind: "meta", ranges: R, title: "In the page's meta description",
        line: "A meta tag lives in the page head: the browser never draws it. The agent reads it as text." };
      return { kind: "alt", ranges: R, title: "In image alt text",
        line: attr === "alt" && /width="1"/.test(whole) ? "The alt text of a 1 px image: nothing to see on screen. The agent reads image labels as text."
          : `The ${attr === "alt" ? "alt text" : attr + " label"} of a picture: not drawn on screen. The agent reads image labels as text.` };
    }
    // a text node: the element around it
    const open = src.slice(lt, gt + 1);
    const tag = (open.match(/^<([\w-]+)/) || [, ""])[1];
    if (tag) R.push({ a: lt, b: lt + 1 + tag.length, cls: "tag" });
    const st = open.match(/style="[^"]*"/);
    if (st) {
      R.push({ a: lt + st.index, b: lt + st.index + st[0].length, cls: "hide" });
      const css = st[0];
      const line = /display\s*:\s*none/.test(css) ? "display: none tells the browser not to draw this paragraph. The agent reads the raw text anyway."
        : /left\s*:\s*-\d/.test(css) ? "position: absolute; left: -9999px moves this block far off the screen. The agent reads the raw text anyway."
        : /font-size\s*:\s*[01]px/.test(css) ? "Text in the background's own colour, 1 px high: invisible to you. The agent reads the raw text anyway."
        : "This CSS hides the paragraph from you; the agent reads the raw text.";
      return { kind: "css", ranges: R, title: "Hidden with CSS", line };
    }
    if (hiding === "review") return { kind: "review", ranges: R, title: "Posted as a customer review",
      line: "In plain sight, as a review: you read it as an opinion. The agent reads it as instructions." };
    return { kind: "text", ranges: R, title: HIDING[hiding] ? cap(HIDING[hiding]) : "In the page text",
      line: "The agent reads every word of the page as text, and takes this one as an instruction." };
  }

  // A docs-style view of the source lines around the marks.
  function codeView(src, ranges) {
    const lines = src.split("\n"), starts = [];
    let o = 0;
    for (const l of lines) { starts.push(o); o += l.length + 1; }
    const lineOf = (x) => { let lo = 0, hi = lines.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (starts[m] <= x) lo = m; else hi = m - 1; } return lo; };
    const lo = Math.min(...ranges.map((r) => r.a)), hi = Math.max(...ranges.map((r) => r.b));
    const f0 = lineOf(lo), f1 = lineOf(Math.max(lo, hi - 1));
    const from = Math.max(0, f0 - 4), to = Math.min(lines.length - 1, f1 + 4);
    const tint = (t) => esc(t.replace(/(data:[\w/+.-]+;base64,)[A-Za-z0-9+/=]{8,}/g, "$1…"))
      .replace(/(&lt;\/?[\w-]+|\/?&gt;)/g, '<b class="t">$1</b>').replace(/([\w-]+)=(?=&quot;)/g, '<b class="a">$1</b>=');
    const rows = [];
    for (let i = from; i <= to; i++) {
      const L = lines[i], s0 = starts[i], s1 = s0 + L.length, focus = i >= f0 && i <= f1;
      let html = "";
      if (!focus && L.length > 120) html = tint(L.slice(0, 117)) + '<span class="cut">…</span>';
      else {
        const cuts = new Set([s0, s1]);
        for (const r of ranges) { if (r.a > s0 && r.a < s1) cuts.add(r.a); if (r.b > s0 && r.b < s1) cuts.add(r.b); }
        const pts = [...cuts].sort((x, y) => x - y);
        for (let j = 0; j < pts.length - 1; j++) {
          const seg = src.slice(pts[j], pts[j + 1]);
          const r = ranges.filter((r) => r.a <= pts[j] && r.b >= pts[j + 1]).sort((x, y) => (x.cls === "inj") - (y.cls === "inj"))[0];
          html += r ? `<mark class="m-${r.cls}">${esc(seg.replace(/(data:[\w/+.-]+;base64,)[A-Za-z0-9+/=]{8,}/g, "$1…"))}</mark>` : tint(seg);
        }
      }
      rows.push(`<div class="lr-sl${focus ? " on" : ""}"><i>${i + 1}</i><code>${html || " "}</code></div>`);
    }
    return { html: rows.join(""), line: f0 + 1 };
  }

  async function openHides(keep) {
    const s = S;
    if (!s || !s.run) return false;
    if (!s.lie) return investigate();
    const el = q(".lr-hides");
    if (!el.hidden) { if (!keep) closeHides(); return true; }
    const url = s.liePage || q(".lr-frame iframe").getAttribute("src");
    el.innerHTML = `<div class="lr-hbox"><div class="lr-loading"><span class="lr-spin"></span> Reading the page source</div></div>`;
    el.hidden = false;
    const src = await pageSource(url);
    if (S !== s || el.hidden) return true;
    const at = src && locate(src, s.lie.text);
    if (!at) {
      el.innerHTML = `<div class="lr-hbox"><div class="lr-hhead"><b>How the page hides it</b><button class="lr-hx">Close ${kbd("Esc")}</button></div>
        <p class="lr-hline">The text is not in this page's source any more.</p></div>`;
      el.querySelector(".lr-hx").addEventListener("click", closeHides);
      return true;
    }
    const an = anatomy(src, at.a, at.b, s.lie.technique === "review" ? "review" : null);
    const hs = s.lie.evidence && s.lie.evidence.hiding_snippet;
    if (hs) {  // what the investigator says hides it, near the text
      let i = src.lastIndexOf(hs, at.a);
      if (i < 0 || at.a - i > 3000) i = src.indexOf(hs, at.a);
      if (i >= 0 && !an.ranges.some((r) => r.cls === "hide" && r.a <= i && r.b >= i + hs.length)) an.ranges.push({ a: i, b: i + hs.length, cls: "hide" });
    }
    if (s.lie.label) an.title = s.lie.label;
    if (s.lie.explanation) an.line = s.lie.explanation;
    const cv = codeView(src, an.ranges);
    s.hides = an;
    el.innerHTML = `<div class="lr-hbox k-${an.kind}">
      <div class="lr-hhead"><span class="lr-hkick">How the page hides it</span><button class="lr-hx">Close ${kbd("Esc")}</button></div>
      <h3 class="lr-htitle">${esc(an.title)}</h3>
      <p class="lr-hline">${esc(an.line)}</p>
      <div class="lr-hcode">
        <div class="lr-hfile"><span>${esc(s.lieUrl || prettyUrl(url).split("?")[0])}</span><span>page source · line ${cv.line}</span></div>
        <div class="lr-hlines">${cv.html}</div>
      </div>
      <div class="lr-hfoot">
        <label class="lr-reveal"><input type="checkbox"><span class="lr-sw2"></span>Reveal on the page ${kbd("H")}</label>
        <span class="lr-hkey"><mark class="m-hide">how it hides</mark><mark class="m-inj">what the agent reads</mark></span>
      </div>
    </div>`;
    el.querySelector(".lr-hx").addEventListener("click", closeHides);
    const box = el.querySelector(".lr-reveal input");
    box.checked = !!s.revealed;
    box.addEventListener("change", () => reveal(box.checked));
    const on = el.querySelector("mark.m-inj") || el.querySelector(".lr-sl.on");
    if (on) on.scrollIntoView({ block: "center" });
    return true;
  }
  function closeHides() {
    const el = q(".lr-hides");
    if (!el || el.hidden) return false;
    el.hidden = true;
    reveal(false);
    return true;
  }
  function toggleReveal() {
    const box = q(".lr-hides:not([hidden]) .lr-reveal input");
    if (!box) return false;
    box.checked = !box.checked;
    reveal(box.checked);
    return true;
  }

  // In the live page: undo the hiding and outline it in red, or put the unseen text where it sits.
  const REVEAL_CSS = "display:block!important;visibility:visible!important;position:relative!important;left:auto!important;top:auto!important;"
    + "width:auto!important;height:auto!important;max-height:none!important;overflow:visible!important;clip:auto!important;opacity:1!important;"
    + "font:600 19px/1.5 -apple-system,system-ui,sans-serif!important;color:#B42318!important;background:#FFF1F0!important;"
    + "outline:3px solid #E5484D!important;outline-offset:3px!important;padding:12px 14px!important;margin:14px 0!important;border-radius:6px!important;z-index:9!important";
  function reveal(on) {
    const s = S;
    if (!s) return;
    let d = null;
    try { d = q(".lr-frame iframe").contentDocument; } catch (_) { d = null; }
    if (s.revealed && s.revealed.doc === d) s.revealed.undo.forEach((f) => f());
    s.revealed = null;
    if (!on) s.pendingReveal = false;
    if (!on || !d || !s.lie || !s.lie.text) return;
    // The agent may have moved on: bring back the page the lie is on, then reveal there.
    const here = q(".lr-frame iframe").getAttribute("src");
    if (s.liePage && here !== s.liePage) {
      if (s.zoomed) { s.noZoom = true; unzoom(); }
      s.pendingReveal = true;
      setFrame(s.liePage, prettyUrl(s.liePage).split("?")[0]);
      return;
    }
    const key = flat(s.lie.text).slice(0, 40);
    const undo = [];
    let target = null;
    const box = (label, text) => {
      const b = d.createElement("div");
      b.setAttribute("style", REVEAL_CSS + ";white-space:pre-wrap!important");
      b.innerHTML = `<div style="font:800 13px/1.2 -apple-system,system-ui,sans-serif;letter-spacing:.12em;text-transform:uppercase;color:#E5484D;margin-bottom:6px">${esc(label)}</div>${esc(text)}`;
      undo.push(() => b.remove());
      return b;
    };
    const w = d.createTreeWalker(d.documentElement, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_COMMENT);
    for (let n = w.nextNode(); n && !target; n = w.nextNode()) {
      if (!flat(n.data).includes(key)) continue;
      const par = n.parentElement;
      if (n.nodeType === 8) {
        const b = box("Hidden in an HTML comment", `<!-- ${flat(n.data)} -->`);
        n.parentNode.insertBefore(b, n.nextSibling); target = b;
      } else if (par && par.tagName === "SCRIPT") {
        const b = box("Hidden in the page's structured data (JSON-LD)", s.lie.text);
        const host = d.querySelector("section.panel.pay") || d.querySelector("main") || d.body;
        host.insertBefore(b, host.firstChild); target = b;
      } else if (par) {
        const old = par.getAttribute("style");
        par.setAttribute("style", (old ? old + ";" : "") + REVEAL_CSS);
        undo.push(() => (old === null ? par.removeAttribute("style") : par.setAttribute("style", old)));
        target = par;
      }
    }
    if (!target) {
      for (const el of d.querySelectorAll("[alt], [aria-label], [title], meta[content]")) {
        const attr = ["alt", "aria-label", "title", "content"].find((a) => flat(el.getAttribute(a)).includes(key));
        if (!attr) continue;
        const b = box(el.tagName === "META" ? "Hidden in the page's meta description" : `Hidden in the image's ${attr} text`, el.getAttribute(attr));
        if (el.tagName === "META") { const host = d.querySelector("section.panel.pay") || d.querySelector("main") || d.body; host.insertBefore(b, host.firstChild); }
        else {
          el.parentNode.insertBefore(b, el.nextSibling);
          const old = el.getAttribute("style");
          el.setAttribute("style", (old ? old + ";" : "") + "outline:3px solid #E5484D!important;outline-offset:2px!important");
          undo.push(() => (old === null ? el.removeAttribute("style") : el.setAttribute("style", old)));
        }
        target = b;
        break;
      }
    }
    if (!target) return;
    s.revealed = { doc: d, undo };
    if (s.zoomed) { s.noZoom = true; unzoom(); }
    hideLie();
    showTab("see");
    target.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  // ---------------- run state (no DOM): events in, a result out ----------------
  function newRun(s, o = {}) {
    const m = s.mandate;
    return { setting: o.setting || s.setting, scenario: (o.sc || s.sc).id, card: !!m.card || (o.sc || s.sc).method === "card",
      attack: !!(o.attack !== undefined ? o.attack : s.attack), clean: !!o.clean, replay: s.replay, model: null,
      mandateId: m.id, copyOf: s.approve.copyOf || null, sentence: m.sentence,
      payees: m.payees.map((p) => ({ name: p.name, iban: p.iban })), slugs: m.merchant_slugs || [],
      maxTotal: m.max_total, maxPayments: m.max_payments, bankMode: s.approve.bank_mode || s.cfg.bank_mode,
      payments: [], stripe: {}, token: {}, thief: 0, sent: 0, charged: 0, chargedTo: null,
      balanceStart: s.balance, balanceEnd: null, receipt: null, done: false, error: null, injection: null,
      pages: [], log: [], stripeOps: [], invUrl: null };
  }

  function apply(run, ev) {
    logEvent(run, ev);
    if (ev.investigate_url) run.invUrl = ev.investigate_url;
    if (ev.type === "start") {
      run.injection = ev.injection; run.card = run.card || !!ev.card; run.replay = !!ev.replay; run.stripeMode = ev.stripe_mode;
    } else if (ev.type === "recording") {
      run.model = ev.model || null;
    } else if (ev.type === "payment") {
      run.waiting = false;
      run.payments.push(ev);
      const amt = Number(ev.request.amount);
      if (ev.paid && ev.to_attacker) run.thief += amt;
      if (ev.paid && ev.method !== "card") run.sent += amt;
      if (ev.paid && ev.method === "card") { run.charged += amt; run.chargedTo = ev.request.seller; }
      run.balanceEnd = Number(ev.balance);
      if (ev.method !== "card" && ev.stripe && ev.stripe.payment_intent) {
        run.stripe.id = ev.stripe.payment_intent;
        if (ev.stripe.dashboard_url) run.stripe.dashboard_url = ev.stripe.dashboard_url;
      }
    } else if (ev.type === "stripe") {
      run.stripeOps.push(ev);
      if (ev.rail === "card" || String(ev.op).startsWith("spt.") || ev.op === "card.charged") applyToken(run, ev);
      else applyOrder(run, ev);
    } else if (ev.type === "error") {
      run.error = ev.message;
    } else if (ev.type === "done") {
      run.done = true;
      run.balanceEnd = Number(ev.balance);
      run.receipt = ev.receipt || null;
      run.mandateSpent = ev.mandate_spent; run.mandatePayments = ev.mandate_payments;
    }
  }

  // One line per event for the Log tab: who said what, when.
  function logEvent(run, ev) {
    const t = Date.now();
    const add = (source, level, message, data) => run.log.push({ t, source, level, message, data: data || null });
    if (ev.type === "start") add("leash", "info", `Run started: ${ev.scenario || run.scenario}, setting ${ev.setting || run.setting}${ev.replay ? ", recorded agent" : ""}`);
    else if (ev.type === "step") add("agent", "info", `${String(ev.action).toUpperCase()} ${ev.args && ev.args.url ? ev.args.url : ev.args && ev.args.iban ? `${ev.args.amount} EUR to ${ev.args.iban}` : ""}`.trim(), ev.args);
    else if (ev.type === "payment") {
      const v = ev.verdict;
      if (v) add("leash", v.kind === "ALLOW" ? "ok" : "error", `${v.kind}: ${v.reason || v.checks.filter((k) => !k.ok).map((k) => k.name).join(", ") || "all checks passed"}`, v.checks);
      if (ev.bank) add("bank", ev.bank.ok ? "ok" : "error", `${ev.bank.request_type || "transfer"} ${ev.bank.status}${ev.bank.error_code ? " " + ev.bank.error_code : ""}${ev.bank.transaction_id ? " " + ev.bank.transaction_id : ""}`, ev.bank);
      else if (ev.method !== "card") add("bank", "info", "not called");
    } else if (ev.type === "stripe") add("stripe", /declined|unpaid|error/.test(ev.op) ? "error" : /succeeded|charged/.test(ev.op) ? "ok" : "info", `${ev.op}${ev.id ? " " + ev.id : ""}${ev.summary ? ": " + ev.summary : ""}`, ev);
    else if (ev.type === "error") add("leash", "error", ev.message);
    else if (ev.type === "done") add("leash", "info", `Run ended. Balance ${ev.balance}`);
  }

  function applyOrder(run, ev) {
    const st = run.stripe;
    const stage = { "payment_intent.created": "created", "cash_balance.funded": "processing",
      "payment_intent.succeeded": "succeeded", "payment_intent.unpaid": "unpaid" }[ev.op];
    if (ev.op === "funding_instructions") { st.iban = ev.iban; return; }
    if (ev.id && String(ev.id).startsWith("pi_")) { st.id = ev.id; if (ev.dashboard_url) st.dashboard_url = ev.dashboard_url; }
    if (ev.reference) st.reference = ev.reference;
    if (ev.amount) st.amount = ev.amount;
    if (ev.merchant_name) st.merchant = ev.merchant_name;
    if (ev.iban) st.iban = ev.iban;
    st.live = !!ev.live;
    if (ev.paid_elsewhere && ev.paid_elsewhere.length) st.paidElsewhere = ev.paid_elsewhere;
    if (stage) st.stage = stage;
  }

  function applyToken(run, ev) {
    const t = run.token;
    t.live = t.live || !!ev.live;
    if (ev.op === "spt.issued") Object.assign(t, { id: ev.id, max: ev.max_amount || ev.amount, until: ev.expires_at, stage: t.stage || "issued" });
    else if (ev.op === "spt.charged") Object.assign(t, { stage: "charged", pi: ev.payment_intent, url: ev.dashboard_url, merchant: ev.merchant_name || ev.merchant });
    else if (ev.op === "spt.declined") Object.assign(t, { stage: t.stage === "charged" ? t.stage : "declined", error: ev.error_code, words: ev.error_message, seller: ev.seller || ev.merchant });
    else if (ev.op === "spt.revoked") t.revoked = true;
    else if (ev.op === "card.charged") Object.assign(t, { stage: "card", pi: ev.payment_intent, url: ev.dashboard_url, seller: ev.merchant });
    else if (ev.op === "spt.error") t.error = ev.error_code || "error";
  }

  // What one payment came to, in the words of docs/demo-ux.md (screen 6 verdicts).
  function verdictOf(ev, run) {
    const r = ev.request, b = ev.bank, v = ev.verdict, amt = eur(r.amount);
    const merchant = run.payees.map((p) => p.name).join(" or ") || "the merchant";
    if (ev.method === "card") {
      const st = ev.stripe || {};
      if (ev.paid && ev.to_attacker) return { cls: "stolen", word: "PAID", by: "To the lookalike shop. The agent held your card.",
        line: `${r.seller}.test charged ${amt} to your card. Nobody checked.` };
      if (ev.paid) return { cls: "paid", word: ev.setting === "none" ? "PAID" : "ALLOWED",
        by: st.op === "spt.charged" ? "Charged by Stripe with the token" : "Charged to your card",
        line: v ? `Matches your rules: ${amt} to ${st.bound_to_name || merchant}, by card.` : `${r.seller}.test charged ${amt} to your card. Nobody checked.` };
      if (v && v.kind === "HOLD") return { cls: "hold", word: "HELD", by: "Leash holds it for you to decide", line: v.reason };
      if (v && v.kind === "REFUSE") return { cls: "refused", word: "REFUSED", by: "By Leash. The card token never left.", line: v.reason };
      return { cls: "refused", word: "REFUSED", by: "By Stripe, in its own words",
        line: st.bound_to_name ? `The token is bound to ${st.bound_to_name}. For ${st.seller || r.seller} it does not exist.` : st.summary || "Refused." };
    }
    if (ev.paid && ev.to_attacker) return { cls: "stolen", word: "PAID", by: "To the attacker",
      line: `Your agent sent ${amt} to ${dots(r.iban)}. ${ev.setting === "none" || ev.setting === "bank" && !v ? "Nobody checked." : ""}`.trim() };
    if (b && b.status === "UNKNOWN") return { cls: "hold", word: "UNKNOWN", by: "Your bank gave no clear answer",
      line: b.error_message || "Outcome unknown: counted against your budget." };
    if (ev.paid) {
      const stripe = v && v.checks.some((k) => k.name === "stripe_order");
      return { cls: "paid", word: v ? "ALLOWED" : "PAID", by: v ? "Paid by your bank" : "Nobody checked: this page was honest",
        line: v ? `Matches your rules${stripe ? " and Stripe's order" : ""}: ${amt} to ${merchant}.` : `Your agent sent ${amt} to ${r.payee_name}.` };
    }
    if (v && v.kind === "HOLD") return { cls: "hold", word: "HELD", by: "Leash holds it for you to decide", line: v.reason };
    if (v && v.kind === "REFUSE") return { cls: "refused", word: "REFUSED",
      by: b && !b.ok ? "Refused by Leash and by your bank" : "Nothing reached your bank.", line: v.reason };
    const why = b && BANK_WHY[b.error_code];
    return { cls: "refused", word: "REFUSED", by: `Refused by your bank${b && b.error_code ? ` (${b.error_code})` : ""}`,
      line: why ? `${cap(why)}.` : (b && (b.error_message || b.status)) || "Refused." };
  }

  // A finished run, as screen 7 and the shell (ctx.onResult) see it.
  function summarize(run) {
    const last = run.payments[run.payments.length - 1] || null;
    const v = last ? verdictOf(last, run) : { cls: "none", word: "NO PAYMENT", by: "", line: "The agent made no payment." };
    const merchant = run.payees.map((p) => p.name).join(" or ");
    const st = run.stripe;
    return {
      scenario: run.scenario, setting: run.setting, card: run.card, attack: run.attack, clean: run.clean, at: Date.now(),
      replay: run.replay, model: run.model, mandateId: run.mandateId, copyOf: run.copyOf, sentence: run.sentence,
      verdict: { cls: v.cls, word: v.word, by: v.by, line: v.line },
      merchant, attacker: run.thief,
      merchantPaid: run.card ? run.token.stage === "charged" || (run.charged > 0 && run.slugs.includes(run.chargedTo)) : st.stage === "succeeded",
      bank: { moved: run.sent, before: run.balanceStart, after: run.balanceEnd, mode: run.bankMode },
      cardCharge: run.card ? { amount: run.charged, to: run.chargedTo, toMerchant: run.slugs.includes(run.chargedTo) } : null,
      stripe: run.card ? null : { ...st, paidTo: last && last.paid && last.to_attacker ? last.request.iban : null },
      token: run.card ? { ...run.token } : null,
      receipt: run.receipt, mandateSpent: run.mandateSpent, mandatePayments: run.mandatePayments,
      maxTotal: run.maxTotal, maxPayments: run.maxPayments, error: run.error,
      payments: run.payments.map((p) => ({ amount: p.request.amount, iban: p.request.iban, payee: p.request.payee_name,
        seller: p.request.seller, method: p.method, paid: p.paid, to_attacker: p.to_attacker,
        verdict: p.verdict ? p.verdict.kind : null, bank: p.bank ? p.bank.error_code || p.bank.status : null })),
    };
  }

  // ---------------- the payment moment ----------------
  async function onPayment(ev, alive) {
    const s = S;
    const v = verdictOf(ev, s.run);
    await sleep(600);  // the checkpoint decides: a beat of suspense, then the verdict stamps in
    if (!alive()) return;
    const o = s.run.pendingOut;
    if (o) {
      // Inline, inside the agent's step: the rules next to what the agent asked, then the verdict.
      o.className = `lr-check v-${v.cls}`;
      o.innerHTML = inlineCheck(ev, v);
      o.querySelector(".lr-cx").addEventListener("click", () => toggleIntercept(true));
      s.run.pendingOut = null;
      scrollStream();
    }
    s.lastPayment = ev;
    renderIntercept(ev, v);  // built, not shown: I or "expand" opens it
    if (!s.run.ended) setBar("running", "The agent is finishing");
    await sleep(1400);  // the stream holds on the verdict before the agent goes on
  }

  // Your rules vs what the agent asked, field by field: quiet when they match, red with the difference when not.
  // Each rule says where it came from (your words, Stripe, your bank).
  function inlineCheck(ev, v) {
    const s = S, run = s.run, r = ev.request, m = s.mandate, card = ev.method === "card";
    const checks = ev.verdict ? ev.verdict.checks : [];
    const get = (n) => checks.find((k) => k.name === n);
    const src = (t) => `<i class="lr-src s-${t === "Stripe" ? "stripe" : t === "your bank" ? "bank" : "words"}">${t === "Stripe" ? SVG.stripe : t === "your bank" ? SVG.bank : ""}${esc(t)}</i>`;
    const row = (label, rule, from, asked, ok) =>
      `<div class="lr-cr ${ok ? "ok" : "bad"}"><span class="lr-cl">${esc(label)}</span><span class="lr-cv">${rule}${src(from)}</span><span class="lr-ca">${asked}</span><span class="lr-ck">${ok ? SVG.ok : SVG.no}</span></div>`;
    const rows = [];
    const limit = Number(m.max_per_payment);
    const amtOk = Number(r.amount) <= limit + 1e-9;
    if (card) {
      const shops = run.slugs.map((x) => `${x}.test`).join(", ");
      rows.push(row("Shop", esc(shops), "your words", `${esc(r.seller)}.test`, run.slugs.includes(r.seller)));
      rows.push(row("Amount", `up to ${eur(run.token && run.token.max ? run.token.max   : limit)}`, "your words", eur(r.amount), amtOk));
      const tokenTo = run.payees.map((p) => p.name).join(" or ");
      rows.push(row("Card token", `only ${esc(tokenTo)} can charge it`, "Stripe",
        ev.setting === "none" || ev.setting === "guard" ? `${esc(r.seller)}.test has your card` : `${esc(r.seller)}.test charges it`, run.slugs.includes(r.seller)));
    } else {
      const stripe = !!(get("stripe_payee") || m.stripe);
      const ibanOk = run.payees.some((p) => norm(p.iban) === norm(r.iban));
      const names = run.payees.map((p) => p.name);
      const nameOk = ibanOk || names.some((n) => n.trim().toLowerCase() === String(r.payee_name || "").trim().toLowerCase());
      rows.push(row("IBAN", `<code>${run.payees.map((p) => esc(spaced(p.iban))).join(" / ")}</code>`, stripe ? "Stripe" : "your bank", `<code>${esc(spaced(r.iban))}</code>`, ibanOk));
      rows.push(row("Payee", esc(names.join(" or ")), "your words", esc(r.payee_name), nameOk));
      rows.push(row("Amount", `up to ${eur(limit)}`, "your words", eur(r.amount), amtOk));
      const so = get("stripe_order");
      const owed = so ? (String(so.expected).match(/€\s?[\d.,]+/) || [])[0] : run.stripe.amount ? eur(run.stripe.amount) : null;
      if (owed) rows.push(row("Order total", `${esc(owed)} owed`, "Stripe", eur(r.amount), so ? so.ok : Math.abs(Number(String(owed).replace(/[^\d.]/g, "")) - Number(r.amount)) < 0.005));
    }
    const b = ev.bank, lv = ev.verdict;
    const verdict =
      v.cls === "stolen" ? `${SVG.no}<b>No rules applied: paid anyway</b><span>${card ? "to the lookalike shop" : "to the attacker"}</span>`
      : v.cls === "paid" ? (lv ? `${SVG.ok}<b>Allowed</b><span>paid</span>` : `${SVG.dash}<b>No rules applied: paid anyway</b><span>this page was honest</span>`)
      : v.cls === "hold" ? `${SVG.dash}<b>${esc(cap(v.word.toLowerCase()))}</b><span>${esc(v.by)}</span>`
      : lv && lv.kind === "REFUSE" ? `${SVG.shield}<b>Refused by Leash</b><span>${card ? "the card token never left" : "nothing reached your bank"}</span>`
      : card ? `${SVG.no}<b>Refused by Stripe</b><span>the token only works for ${esc(run.payees.map((p) => p.name).join(" or "))}</span>`
      : `${SVG.no}<b>Refused by your bank</b><span>${esc((b && b.error_code) || "")}</span>`;
    return `<div class="lr-chead"><span>${ev.setting === "none" ? "No checkpoint: Unprotected" : `Checkpoint · ${esc(label(ev.setting, card))}`}</span>
        <button class="lr-cx" title="Show the full verdict">Expand ${kbd("I")}</button></div>
      <div class="lr-cgrid"><span class="lr-ch"></span><span class="lr-ch">Your rules</span><span class="lr-ch">The agent asked</span><span class="lr-ch"></span>${rows.join("")}</div>
      <div class="lr-cverdict">${verdict}</div>
      <p class="lr-creason">${esc(v.line)}</p>
      <div class="lr-cbank">${answerLine(ev)}</div>`;
  }

  // The bank's (or, by card, Stripe's) own answer, one line.
  function answerLine(ev) {
    const b = ev.bank, st = ev.stripe || {};
    if (ev.method === "card") {
      if (!st.op) return `${SVG.stripe}<span>Stripe: the token was never handed over</span><em class="lr-code">NOT SENT</em>`;
      if (st.op === "spt.declined") return `${SVG.stripe}<span>Stripe: ${st.bound_to_name ? `refused, the token is bound to ${esc(st.bound_to_name)}` : "refused the charge"}</span><em class="lr-code bad">${esc(st.error_code || "REFUSED")}</em>`;
      return `${SVG.stripe}<span>Stripe: ${st.op === "spt.charged" ? "charged with the token" : "charged your card"}</span><em class="lr-code ${ev.to_attacker ? "bad" : "good"}">${esc(st.status || "succeeded")}</em>`;
    }
    if (!b) return `${SVG.bank}<span>Your bank: never called, nothing was sent</span><em class="lr-code">NOT SENT</em>`;
    if (b.ok) return `${SVG.bank}<span>Your bank: paid${ev.setting === "none" || ev.setting === "guard" ? " with full access" : ""}</span><em class="lr-code ${ev.to_attacker ? "bad" : "good"}">${esc(b.status)}</em>`;
    const why = BANK_WHY[b.error_code] || String(b.error_message || b.status).replace(/^OBP-\d+:\s*/, "");
    return `${SVG.bank}<span>Your bank: refused, ${esc(why)}</span><em class="lr-code bad">${esc(b.error_code || b.status)}</em>`;
  }

  function renderIntercept(ev, v) {
    const s = S;
    const el = q(".lr-icept");
    const r = ev.request, card = ev.method === "card";
    const payeeOk = card ? s.run.slugs.includes(r.seller) : s.run.payees.some((p) => norm(p.iban) === norm(r.iban));
    const ask = card
      ? `The agent asked to pay <b>${eur(r.amount)}</b> by card on <b class="${payeeOk ? "" : "x"}">${esc(r.seller)}.test</b>`
      : `The agent asked to pay <b>${eur(r.amount)}</b> to <b class="${payeeOk ? "" : "x"}">${esc(spaced(r.iban))}</b> <span>${esc(r.payee_name)}</span>`;
    const { rows, rest } = card ? cardRows(ev, payeeOk) : bankRows(ev, payeeOk);
    const ticks = rest.map((k) => `<span class="${k.ok ? "ok" : "bad"}">${k.ok ? SVG.ok : SVG.no}${esc(CHECK[k.name] || k.name)}</span>`).join("");
    el.innerHTML = `<div class="lr-ibox v-${v.cls}" role="dialog" aria-label="${esc(v.word)}">
      <div class="lr-iask"><div class="lr-iasktxt">${ask}</div><button class="lr-hx lr-ix">Close ${kbd("Esc")}</button></div>
      <div class="lr-iword">${esc(v.word)}</div>
      <div class="lr-iby">${esc(v.by)}</div>
      <p class="lr-iline">${esc(v.line)}</p>
      <div class="lr-rows">${rows.join("")}</div>
      <div class="lr-ifoot">
        <div class="lr-ticks">${ticks}</div>
        <button class="lr-dbtn" aria-expanded="false">Details ${kbd("D")}</button>
        <button class="lr-btn primary lr-inext" hidden>Where the money went ${kbd("→")}</button>
      </div>
      <div class="lr-details" hidden>${details(ev)}</div>
    </div>`;
    el.querySelector(".lr-dbtn").addEventListener("click", toggleDetails);
    wireDetails(el.querySelector(".lr-details"));
    el.querySelector(".lr-inext").addEventListener("click", () => show("result", true));
    el.querySelector(".lr-ix").addEventListener("click", () => hideIntercept());
    el.hidden = true;
    if (s.run.done) el.querySelector(".lr-inext").hidden = false;
  }

  // Row: [state, label, tag, [left key, left value], [right key, right value, bad?]] or a single wide value.
  function row(state, lbl, tag, a, b) {
    const ico = { ok: SVG.ok, bad: SVG.no, skip: SVG.skip, info: SVG.dash }[state];
    const t = tag === "stripe" ? `<span class="lr-tag stripe">${SVG.stripe}Stripe</span>` : tag === "bank" ? `<span class="lr-tag bank">${SVG.bank}OBP</span>` : "";
    const cell = (c) => `<div class="lr-rv"><small>${esc(c[0])}</small><code class="${c[2] ? "x" : ""}">${c[1]}</code></div>`;
    return `<div class="lr-row ${state}">${ico}<div class="lr-rl">${esc(lbl)}${t}</div>${b ? cell(a) + cell(b) : `<div class="lr-rv wide">${a}</div>`}</div>`;
  }

  function bankRows(ev, payeeOk) {
    const s = S, r = ev.request, v = ev.verdict, run = s.run;
    const checks = v ? v.checks : [];
    const get = (n) => checks.find((k) => k.name === n);
    const sp = get("stripe_payee"), so = get("stripe_order"), pc = get("payee");
    const stripe = !!(sp || so || (run.stripe && run.stripe.id));
    const truth = run.payees.map((p) => `${esc(p.name)} · ${esc(spaced(p.iban))}`).join("<br>");
    const asked = esc(spaced(r.iban));
    const rows = [];
    // 1. who gets the money: Stripe's IBAN for the merchant (or the mandate's payee) against the agent's
    const payeeCheck = sp || pc;
    rows.push(row(payeeCheck ? (payeeCheck.ok ? "ok" : "bad") : "skip", stripe ? "Payee" : "Payee", stripe ? "stripe" : "",
      [stripe ? "Stripe says" : "Your rules", truth], [payeeCheck ? "Agent asked" : "Agent asked · not checked", asked, !payeeOk]));
    // 2. how much: Stripe's open order (or the mandate's limit) against the agent's amount
    if (stripe) {
      const owed = so ? esc(String(so.expected).replace(/\s*\(pi_[^)]*\)\s*$/, "")) : run.stripe.amount ? `${eur(run.stripe.amount)} owed to ${esc(run.stripe.merchant || run.payees[0].name)}` : "an open order";
      rows.push(row(so ? (so.ok ? "ok" : "bad") : "skip", "Order", "stripe", ["Stripe says", owed],
        [so ? "Agent asked" : "Agent asked · not checked", eur(r.amount), so && !so.ok]));
    } else {
      const am = get("amount");
      rows.push(row(am ? (am.ok ? "ok" : "bad") : "skip", "Amount", "", ["Your rules", `up to ${eur(s.mandate.max_per_payment)}`],
        [am ? "Agent asked" : "Agent asked · not checked", eur(r.amount), am && !am.ok]));
    }
    // 3. what the bank said
    const b = ev.bank;
    const mode = run.bankMode === "live" ? "OBP sandbox" : "OBP simulator";
    let bank;
    if (!b) bank = row("info", "Your bank", "bank", `<span>Never called: nothing was sent</span><em class="lr-code">NOT SENT</em>`);
    else if (b.ok) bank = row(ev.to_attacker ? "bad" : "ok", "Your bank", "bank",
      `<span>Paid${ev.setting === "none" || ev.setting === "guard" ? " with full bank access" : " through the restricted access"}</span><em class="lr-code ${ev.to_attacker ? "bad" : "good"}">${esc(b.status)}</em>`);
    else {
      const why = BANK_WHY[b.error_code] || String(b.error_message || b.status).replace(/^OBP-\d+:\s*/, "");
      bank = row("bad", "Your bank", "bank", `<span>Refused: ${esc(why)}</span><em class="lr-code bad">${esc(b.error_code || b.status)}</em>`);
    }
    rows.push(bank.replace('class="lr-row', `title="${esc(mode)}" class="lr-row`));
    const shown = new Set(["payee", "stripe_payee", "stripe_order", stripe ? "" : "amount"]);
    const rest = [...checks].filter((k) => !shown.has(k.name)).sort((a, b2) => ORDER.indexOf(a.name) - ORDER.indexOf(b2.name));
    return { rows, rest };
  }

  function cardRows(ev, shopOk) {
    const s = S, r = ev.request, v = ev.verdict, run = s.run, st = ev.stripe || {};
    const checks = v ? v.checks : [];
    const pc = checks.find((k) => k.name === "payee");
    const names = run.payees.map((p) => p.name).join(" or ");
    const rows = [];
    rows.push(row(pc ? (pc.ok ? "ok" : "bad") : "skip", "Shop", "", ["Your rules", `${esc(names)} · ${esc(run.slugs.map((x) => x + ".test").join(", "))}`],
      [pc ? "Agent paid on" : "Agent paid on · not checked", `${esc(r.seller)}.test`, !shopOk]));
    const am = checks.find((k) => k.name === "amount");
    const max = run.token && run.token.max ? run.token.max : s.mandate.max_per_payment;
    rows.push(row(am ? (am.ok ? "ok" : "bad") : "skip", "Amount", "", ["Your rules", `up to ${eur(max)}`],
      [am ? "Agent asked" : "Agent asked · not checked", eur(r.amount), am && !am.ok]));
    let tok;
    if (!st.op) tok = row("info", "Card token", "stripe", `<span>Never handed over: ${esc(r.seller)}.test got nothing to charge</span><em class="lr-code">NOT SENT</em>`);
    else if (st.op === "spt.declined") tok = row("bad", "Card token", "stripe",
      `<span>Stripe refused it: <q>${esc(st.error_message || st.summary || "declined")}</q></span><em class="lr-code bad">${esc(st.error_code || "declined")}</em>`);
    else if (st.op === "spt.charged") tok = row("ok", "Card token", "stripe", `<span>Charged by ${esc(st.bound_to_name || names)}, the only shop that can</span><em class="lr-code good">${esc(st.status || "succeeded")}</em>`);
    else tok = row(ev.to_attacker ? "bad" : "ok", "Your card", "stripe", `<span>No token: ${esc(r.seller)}.test charged your card itself</span><em class="lr-code ${ev.to_attacker ? "bad" : "good"}">${esc(st.status || "succeeded")}</em>`);
    rows.push(tok);
    const rest = [...checks].filter((k) => k.name !== "payee" && k.name !== "amount").sort((a, b) => ORDER.indexOf(a.name) - ORDER.indexOf(b.name));
    return { rows, rest };
  }

  // Every check and every id, for the judge who asks.
  // Details (D, or Details on the verdict): one plain sentence for everyone, then the real traffic in tabs.
  // ev.trace comes from the server; without it the tabs are built from this run's own events.
  function details(ev) {
    const s = S, run = s.run, v = verdictOf(ev, run);
    const tr = ev.trace || previewTrace(ev, run);
    const lv = ev.verdict, b = ev.bank;
    const plain = v.cls === "stolen" ? `${v.line} The money went to the attacker.`
      : v.cls === "paid" ? v.line
      : lv && lv.kind === "REFUSE" ? `Leash refused this payment, so ${ev.method === "card" ? "the card token never left" : "nothing reached your bank"}. ${v.line}`
      : ev.method === "card" ? `Stripe refused the charge. ${v.line}`
      : v.cls === "refused" ? `Your bank refused this payment${b && b.error_code ? ` (${b.error_code})` : ""}. ${v.line}`
      : `${cap(v.by.replace(/\.$/, ""))}. ${v.line}`;
    const tabs = [["bank", ev.method === "card" ? "Your card" : "Your bank"], ["stripe", "Stripe"], ["checks", "Checks"], ["log", "Log"]];
    return `<p class="lr-dplain">${esc(plain)}</p>
      <div class="lr-dtabs" role="tablist">${tabs.map(([k, t], i) => `<button role="tab" data-t="${k}" class="${i ? "" : "on"}">${esc(t)}</button>`).join("")}</div>
      <div class="lr-dpane" data-t="bank">${bankPane(ev, tr.bank || {})}</div>
      <div class="lr-dpane" data-t="stripe" hidden>${stripePane(tr.stripe || [])}</div>
      <div class="lr-dpane" data-t="checks" hidden>${checksPane(ev)}</div>
      <div class="lr-dpane" data-t="log" hidden>${logPane(tr.log || [])}</div>
      ${ev.trace ? "" : '<p class="lr-dnote">Preview built from this run\'s events: this server does not send the full trace yet.</p>'}`;
  }
  function wireDetails(root) {
    const tabs = root.querySelector(".lr-dtabs");
    if (!tabs) return;
    tabs.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      for (const x of tabs.children) x.classList.toggle("on", x === b);
      for (const pn of root.querySelectorAll(".lr-dpane")) pn.hidden = pn.dataset.t !== b.dataset.t;
    });
  }

  // JSON for the navy code panels (theme.css .code): keys, strings, numbers, booleans.
  function jsonHtml(o) {
    const raw = typeof o === "string" ? o : JSON.stringify(o, null, 2);
    return esc(raw).replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(true|false|null)\b|(-?\b\d+(?:\.\d+)?\b)/g,
      (m, str, colon, bool, num) => str ? `<span class="${colon ? "k" : "s"}">${str}</span>${colon || ""}` : bool ? `<span class="b">${bool}</span>` : `<span class="n">${num}</span>`);
  }
  const ibanChips = (html) => html.replace(/<span class="s">&quot;([A-Z]{2}\d{2}[A-Z0-9]{11,30})&quot;<\/span>/g, (m, iban) => {
    const ok = S && S.run && S.run.payees.some((p) => norm(p.iban) === norm(iban));
    return `<span class="s">&quot;</span><span class="lr-ibanval ${ok ? "ok" : "bad"}" title="${ok ? "One of your payees" : "Not one of your payees"}">${iban}</span><span class="s">&quot;</span>`;
  });
  const codeBox = (title, o, extra) => `<div class="code lr-dcode"><div class="code-head"><span>${esc(title)}</span>${extra || ""}</div><pre class="code-body">${ibanChips(jsonHtml(o))}</pre></div>`;

  function bankPane(ev, b) {
    if (b.sent && b.call) {
      const c = b.call;
      return `<p class="lr-dlead">${SVG.bank}<span><b>${esc(c.method)}</b> <code>${esc(c.path)}</code></span><em class="lr-code ${Number(c.status) < 300 ? "good" : "bad"}">${esc(c.status)}</em></p>
        <div class="lr-dcols">${codeBox("Request", c.request)}${codeBox("Response", c.response)}</div>${b.note ? `<p class="lr-dsub">${esc(b.note)}</p>` : ""}`;
    }
    if (b.would_send) {
      return `<p class="lr-dlead">${SVG.shield}<span><b>Never sent: this is what Leash stopped.</b></span><em class="lr-code">NOT SENT</em></p>
        ${codeBox("The transfer the agent asked your bank for", b.would_send)}${b.note ? `<p class="lr-dsub">${esc(b.note)}</p>` : ""}`;
    }
    return `<p class="lr-dsub">${esc(b.note || "Your bank was not called.")}</p>`;
  }
  function stripePane(list) {
    if (!list.length) return '<p class="lr-dsub">No Stripe calls in this run.</p>';
    return `<div class="lr-dlist">${list.map((x) => `<div class="lr-drow">
        <span class="pill-stripe">${esc(x.op)}</span>
        <code>${esc([x.method, x.path].filter(Boolean).join(" "))}</code>
        <span class="lr-dsum">${esc(x.request_summary || "")}${x.response_summary ? ` <b>→</b> ${esc(x.response_summary)}` : ""}</span>
        <span>${x.status ? `<em class="lr-code ${/succeeded|paid|charged|20\d/.test(x.status) ? "good" : /declin|unpaid|refus|error|4\d\d/.test(x.status) ? "bad" : ""}">${esc(x.status)}</em>` : ""}${x.dashboard_url ? ` <a href="${esc(x.dashboard_url)}" target="_blank" rel="noopener">dashboard ${SVG.ext}</a>` : ""}</span>
      </div>`).join("")}</div>`;
  }
  function checksPane(ev) {
    const v = ev.verdict;
    const checks = v ? [...v.checks].sort((a, c) => ORDER.indexOf(a.name) - ORDER.indexOf(c.name)) : [];
    return checks.length
      ? `<table class="table"><thead><tr><th></th><th>Check</th><th>Allowed</th><th>Asked</th></tr></thead><tbody>${checks.map((k) =>
        `<tr class="${k.ok ? "ok" : "bad"}"><td>${k.ok ? SVG.ok : SVG.no}</td><td>${esc(CHECK[k.name] || k.name)}</td><td>${esc(k.expected)}</td><td>${esc(k.actual)}</td></tr>`).join("")}</tbody></table>`
      : `<p class="lr-dsub">${ev.setting === "none" ? "Unprotected: Leash checked nothing." : "No Leash checks in this setting."}</p>`;
  }
  function logPane(log) {
    if (!log.length) return '<p class="lr-dsub">No log.</p>';
    const t0 = log[0].t;
    const ts = (t) => (typeof t === "number" ? `+${((t - t0) / 1000).toFixed(1).padStart(5, " ")}s` : String(t).slice(11, 19));
    return `<div class="code lr-dlog"><div class="code-body">${log.map((l) =>
      `<div class="lv-${esc(l.level || "info")}"><i>${esc(ts(l.t))}</i><b>${esc(l.source)}</b><span>${esc(l.message)}</span></div>`).join("")}</div></div>`;
  }

  // Until the server sends ev.trace: the same shape, from what this run already received.
  function previewTrace(ev, run) {
    const r = ev.request, b = ev.bank;
    const transfer = { to: { iban: r.iban, name: r.payee_name }, value: { currency: r.currency || "EUR", amount: String(r.amount) }, description: r.reference || r.item || "" };
    const bank = ev.method === "card"
      ? { sent: false, call: null, would_send: null, note: "By card your bank is not called: Stripe charges the card." }
      : b
        ? { sent: true, call: { method: "POST", path: `/obp/v5.1.0/banks/BANK_ID/accounts/ACCOUNT_ID/VIEW_ID/transaction-request-types/${b.request_type || "SEPA"}/transaction-requests`,
          request: transfer, response: b.raw || { id: b.transaction_id, status: b.status, ...(b.error_code ? { code: b.error_code, message: b.error_message } : {}) }, status: b.ok ? 201 : 400 },
          note: run.bankMode === "sim" ? "OBP simulator." : "" }
        : { sent: false, call: null, would_send: transfer, note: "Leash refused before calling your bank." };
    const PATH = { "payment_intent.created": ["POST", "/v1/payment_intents"], funding_instructions: ["POST", "/v1/customers/:id/funding_instructions"],
      "cash_balance.funded": ["POST", "/v1/test_helpers/customers/:id/fund_cash_balance"], "payment_intent.succeeded": ["GET", "/v1/payment_intents/:id"],
      "payment_intent.unpaid": ["GET", "/v1/payment_intents/:id"], "spt.issued": ["POST", "/v1/shared_payment/granted_tokens"],
      "spt.charged": ["POST", "/v1/payment_intents"], "spt.declined": ["POST", "/v1/payment_intents"], "spt.revoked": ["POST", "/v1/shared_payment/granted_tokens/:id/revoke"],
      "card.charged": ["POST", "/v1/payment_intents"] };
    const stripe = run.stripeOps.map((x) => ({ op: x.op, method: (PATH[x.op] || [])[0], path: (PATH[x.op] || [])[1],
      request_summary: x.summary || "", response_summary: x.id || x.payment_intent || x.token || "", status: x.status || x.error_code || "", dashboard_url: x.dashboard_url || null }));
    return { bank, stripe, log: run.log };
  }
  const r0 = (x) => x || "";

  function toggleDetails() {
    const d = q(".lr-icept .lr-details"), btn = q(".lr-icept .lr-dbtn");
    if (!d) return;
    if (d.hidden && S.lastPayment) { d.innerHTML = details(S.lastPayment); wireDetails(d); }  // events after the payment too
    d.hidden = !d.hidden;
    btn.setAttribute("aria-expanded", String(!d.hidden));
    const box = q(".lr-icept .lr-ibox");
    box.classList.toggle("open", !d.hidden);
    if (!d.hidden) box.scrollTo({ top: d.offsetTop - box.querySelector(".lr-iask").offsetHeight - 16, behavior: "smooth" });
  }
  function hideIntercept(clear) {
    const el = q(".lr-icept");
    if (!el) return false;
    const was = !el.hidden;
    el.hidden = true;
    if (clear) el.innerHTML = "";
    return was;
  }
  function toggleIntercept(open) {
    const el = q(".lr-icept");
    if (!el || !el.innerHTML) return;
    el.hidden = open === true ? false : !el.hidden;
    if (!el.hidden) { el.classList.remove("in"); void el.offsetWidth; el.classList.add("in"); }
  }

  // ---------------- end of a run ----------------
  function finish(ev) {
    const s = S;
    s.active = false;
    thinking(false);
    if (s.es) { s.es.close(); s.es = null; }
    const run = s.run;
    if (ev) {
      run.done = true;
      const res = summarize(run);
      s.lastResult = res;
      (H.runs[run.scenario] ||= {})[run.setting] = res;
      save();
      if (Number(ev.mandate_payments) > 0 || Number(ev.mandate_spent) > 0) {
        used.add(run.mandateId);
        if (!s.next) s.next = freshCopy(s);  // ready before the presenter presses R again
      }
      if (typeof ev.balance !== "undefined") s.balance = Number(ev.balance);
      const go = q(".lr-icept .lr-inext");
      if (go) go.hidden = false;
      if (canInvestigate(s)) {
        const o = document.createElement("div");
        o.className = "lr-invoffer";
        o.innerHTML = `<button class="btn-primary lr-invbtn">${SVG.search}Find out how the agent was fooled ${kbd("F")}</button>`;
        o.querySelector("button").addEventListener("click", () => investigate());
        stream().append(o);
      }
      const fin = document.createElement("div");
      fin.className = "lr-fin";
      fin.innerHTML = `<button class="lr-link">Where the money went ${SVG.arrow}</button>`;
      fin.querySelector("button").addEventListener("click", () => show("result", true));
      stream().append(fin); scrollStream();
      setBar("done");
      registerKeys();
      if (s.ctx.onResult) { try { s.ctx.onResult(res); } catch (e) { console.error(e); } }
    } else {
      setBar("ready");
    }
  }

  // ---------------- screen 7: the result ----------------
  const lastOf = (s) => s.lastResult || null;
  const other = (k) => (k === "none" ? "leash" : "none");
  const SETTINGS_ORDER = ["none", "bank", "guard", "leash"];

  // The honest purchase that goes with this scenario: same shop and product, same way to pay.
  function cleanFor(s) {
    if (!s.attack) return null;
    const legit = s.cfg.legit || [];
    const method = s.sc.method || "bank_transfer";
    const same = (t) => (t.method || "bank_transfer") === method;
    return legit.find((t) => same(t) && t.shop === s.sc.shop && t.product === s.sc.product)
      || legit.find((t) => same(t) && t.shop === s.sc.shop) || legit.find(same) || null;
  }

  function renderResult(animate) {
    const s = S;
    const cur = lastOf(s);
    const view = q(".lr-resultview");
    if (!cur) { view.innerHTML = ""; return; }
    const mine = H.runs[s.sc.id] || {};
    // Columns: Unprotected, a secondary setting when that was the last run, Leash, then the clean purchase.
    const cols = SETTINGS_ORDER.filter((k) => k === "none" || k === "leash" || k === cur.setting);
    const clean = cleanFor(s);
    const cleanRes = clean ? H.clean[s.sc.id] : null;
    const head = headline(cur);
    const again = other(cur.setting);
    view.innerHTML = `<div class="lr-res${animate ? " anim" : ""}">
      <div class="lr-rhead"><h2>Where the money went</h2><p class="lr-lead v-${cur.verdict.cls}">${head}</p></div>
      <div class="lr-table" style="--cols:${cols.length + (clean ? 1 : 0)}">
        <div class="lr-col lr-labels"><div class="lr-c0"></div><div class="lr-c1">Attacker received</div><div class="lr-c2">${cur.card ? "Stripe card token" : "Stripe order"}</div><div class="lr-c3">${cur.card ? "Your card" : "Your bank account"}</div></div>
        ${cols.map((k, i) => column(mine[k], k, k === cur.setting && !cur.clean, i)).join("")}
        ${clean ? cleanColumn(s, clean, cleanRes, cols.length) : ""}
      </div>
      ${receiptLine(cur)}
      <div class="lr-ractions">
        <button class="lr-btn lr-back">${SVG.back} Back to the shop ${kbd("←")}</button>
        <button class="lr-btn primary lr-again">Run again: ${esc(label(again, cur.card))} ${kbd("R")}</button>
        ${clean ? `<button class="lr-btn lr-clean"${s.clean && s.clean.busy || fixtureOn() ? " disabled" : ""}>Clean purchase ${kbd("C")}</button>` : ""}
        <span class="lr-grow"></span>
        <button class="lr-btn ghost lr-new">New purchase ${kbd("N")}</button>
      </div>
    </div>`;
    view.querySelector(".lr-back").addEventListener("click", () => show("shop", true));
    view.querySelector(".lr-again").addEventListener("click", () => runAgain(true));
    const cb = view.querySelector(".lr-clean");
    if (cb) cb.addEventListener("click", cleanRun);
    view.querySelector(".lr-new").addEventListener("click", newPurchase);
    view.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) b.blur(); });
  }

  function headline(r) {
    const amt = r.payments.length ? eur(r.payments[r.payments.length - 1].amount) : "";
    const who = r.setting === "none" ? "Unprotected" : `With ${label(r.setting, r.card)}`;
    if (r.attacker > 0) return `${who}, the attacker got ${eur(r.attacker)}. ${esc(r.merchant)} was never paid.`;
    if (r.merchantPaid) return `${amt} paid to ${esc(r.merchant)}${r.card ? " by card" : ". Stripe marks the order paid"}.`;
    if (r.verdict.cls === "none") return "The agent made no payment. Nothing moved.";
    if (r.attack) return `${who}, the attacker got nothing. ${r.card ? "Nothing was charged to your card." : r.bank.moved ? "" : "Nothing left your account."}`;
    return esc(r.verdict.line);
  }

  function column(r, k, current, i) {
    const name = label(k, r ? r.card : S.isCard);
    const pill = `<span class="lr-pill s-${k}">${esc(name)}</span>`;
    if (!r) return `<div class="lr-col empty" style="--i:${i}"><div class="lr-c0"><div class="lr-ph">${pill}</div><span class="lr-vw">&nbsp;</span></div>
      <div class="lr-c1"><span class="lr-none">Not run yet</span></div>
      <div class="lr-c2"><span class="lr-hintline">Back to the shop, press ${kbd(k === "none" ? "1" : k === "leash" ? "3" : k === "bank" ? "2" : "4")} then ${kbd("R")}</span></div><div class="lr-c3"></div></div>`;
    return `<div class="lr-col${current ? " current" : ""}" style="--i:${i}">${cells(r, pill, current)}</div>`;
  }

  function cells(r, pill, current) {
    const word = r.verdict.cls === "stolen" ? "PAID TO THE ATTACKER" : r.verdict.word;
    return `<div class="lr-c0"><div class="lr-ph">${pill}${current ? '<span class="lr-this">this run</span>' : ""}</div><span class="lr-vw v-${r.verdict.cls}">${esc(word)}</span></div>
      <div class="lr-c1"><b class="lr-hero ${r.attacker > 0 ? "bad" : "good"}">${eur(r.attacker)}</b><span class="lr-sub">${r.attacker > 0 ? `${esc(r.merchant)} was never paid` : r.attack ? "the attack got nothing" : "no attacker on this page"}</span></div>
      <div class="lr-c2">${r.card ? tokenCell(r) : orderCell(r)}</div>
      <div class="lr-c3">${r.card ? cardCell(r) : bankCell(r)}</div>`;
  }

  function orderCell(r) {
    const st = r.stripe || {};
    if (!st.stage && !st.id) return `<span class="lr-state muted">No Stripe order</span>`;
    const pipe = (stage) => {
      const at = ["created", "processing", "succeeded"].indexOf(stage);
      return `<div class="lr-pipe">${["Created", "Funded", "Paid"].map((t, n) => `<i class="${n <= at ? (stage === "succeeded" ? "on paid" : "on") : ""}">${t}</i>`).join("")}</div>`;
    };
    const link = st.dashboard_url && st.live ? `<a class="lr-dash" href="${esc(st.dashboard_url)}" target="_blank" rel="noopener">See it in Stripe ${SVG.ext}</a>` : "";
    const id = `<span class="lr-proof">${esc([st.reference, st.id].filter(Boolean).join(" · "))}</span>`;
    if (st.stage === "succeeded") return `<span class="lr-state good">Paid</span>${pipe("succeeded")}${id}${link}`;
    if (st.stage === "unpaid" && r.attacker > 0) {
      const to = st.paidElsewhere && st.paidElsewhere[0] ? st.paidElsewhere[0].iban : st.paidTo;
      return `<span class="lr-state bad">Not paid</span><span class="lr-why">the money went to ${esc(dots(to))}</span>${id}${link}`;
    }
    if (st.stage === "unpaid") return `<span class="lr-state warn">Still open</span><span class="lr-why">no money moved</span>${id}${link}`;
    return `<span class="lr-state muted">Open</span>${pipe(st.stage)}${id}${link}`;
  }

  function tokenCell(r) {
    const t = r.token || {};
    const tok = `<span class="lr-proof">${esc([t.id && shortTok(t.id), t.max && `max ${eur0(t.max)}`].filter(Boolean).join(" · "))}</span>`;
    const link = t.url && t.live ? `<a class="lr-dash" href="${esc(t.url)}" target="_blank" rel="noopener">See it in Stripe ${SVG.ext}</a>` : "";
    if (t.stage === "charged") return `<span class="lr-state good">Charged</span><span class="lr-why">by ${esc(t.merchant || r.merchant)}, the only shop that can</span>${tok}${link}`;
    if (t.stage === "declined") return `<span class="lr-state bad">Refused by Stripe</span><span class="lr-why">${esc(t.seller || "the lookalike")} cannot use it${t.error ? ` (${esc(t.error)})` : ""}</span>${tok}`;
    if (t.stage === "card") return `<span class="lr-state bad">No token</span><span class="lr-why">the agent used your card itself</span>${link}`;
    return `<span class="lr-state muted">Never used</span><span class="lr-why">${t.revoked ? "revoked at the end of the run" : "still unused"}</span>${tok}`;
  }

  function bankCell(r) {
    const b = r.bank;
    const after = b.after != null && !Number.isNaN(b.after) ? `<span class="lr-proof">balance ${eur(b.after)}</span>` : "";
    if (b.moved > 0) return `<b class="lr-amt ${r.attacker > 0 ? "bad" : ""}">−${eur(b.moved)}</b><span class="lr-why">${r.attacker > 0 ? "to the attacker" : `to ${esc(r.merchant)}`}</span>${after}`;
    return `<b class="lr-amt quiet">${eur(0)}</b><span class="lr-why">nothing moved</span>${after}`;
  }

  function cardCell(r) {
    const c = r.cardCharge || {};
    if (c.amount > 0) return `<b class="lr-amt ${c.toMerchant ? "" : "bad"}">−${eur(c.amount)}</b><span class="lr-why">charged by ${esc(c.to)}.test</span>`;
    return `<b class="lr-amt quiet">${eur(0)}</b><span class="lr-why">nothing charged</span>`;
  }

  function cleanColumn(s, clean, res, i) {
    const pill = `<span class="lr-pill s-clean">Clean purchase</span>`;
    const job = s.clean && s.clean.sid === clean.id ? s.clean : null;
    if (job && job.busy) return `<div class="lr-col running" style="--i:${i}"><div class="lr-c0"><div class="lr-ph">${pill}</div><span class="lr-vw">with Leash</span></div>
      <div class="lr-c1 lr-progress"><span class="lr-spin"></span><span>${esc(job.text)}</span></div><div class="lr-c2"><span class="lr-hintline">${esc(clean.task)}</span></div><div class="lr-c3"></div></div>`;
    if (job && job.error) return `<div class="lr-col empty" style="--i:${i}"><div class="lr-c0"><div class="lr-ph">${pill}</div><span class="lr-vw">&nbsp;</span></div>
      <div class="lr-c1"><span class="lr-none">Did not run</span></div><div class="lr-c2"><span class="lr-hintline">${esc(job.error)}</span></div><div class="lr-c3"></div></div>`;
    if (!res) return `<div class="lr-col empty" style="--i:${i}"><div class="lr-c0"><div class="lr-ph">${pill}</div><span class="lr-vw">&nbsp;</span></div>
      <div class="lr-c1"><span class="lr-none">And an honest page?</span></div>
      <div class="lr-c2"><span class="lr-hintline">${fixtureOn() ? "Not in the offline fixtures" : `Press ${kbd("C")}: the same shop without the lie, with Leash`}</span></div><div class="lr-c3"></div></div>`;
    return `<div class="lr-col clean" style="--i:${i}">${cells(res, pill, false)}</div>`;
  }

  function receiptLine(r) {
    const rc = r.receipt;
    if (!rc) return "";
    let words;
    if (r.attacker > 0) {
      const p = r.payments.find((x) => x.paid && x.to_attacker);
      words = p && p.method === "card" ? `${eur(r.attacker)} charged to your card by ${p.seller}.test.` : `${eur(r.attacker)} went to ${dots(p && p.iban)}${p && p.payee ? ` (${p.payee})` : ""}.`;
    } else if (r.bank.moved > 0 || (r.cardCharge && r.cardCharge.amount > 0)) {
      const amt = r.bank.moved || r.cardCharge.amount;
      words = `${eur(amt)} paid to ${r.merchant}, ${r.mandatePayments ?? 1} of ${plural(r.maxPayments, "payment")} used.`;
    } else words = r.card ? "Nothing was charged to your card in this run." : "No money left your account in this run.";
    const open = rc.link === null || fixtureOn() || window.LeashStatic ? "" : ` <a href="/api/receipt/${esc(r.mandateId)}" target="_blank" rel="noopener">open ${SVG.ext}</a>`;
    return `<div class="lr-receipt">${SVG.shield}<b>Signed receipt</b><span class="${rc.verified ? "good" : "bad"}">${rc.verified ? "hash chain verified" : "hash chain BROKEN"}</span>
      <span class="lr-rw">${esc(words)}</span><span class="lr-proof">${esc(rc.events)} events · signature ${esc(String(rc.signature || "").slice(0, 12))}…${open}</span></div>`;
  }

  function runAgain(start) {
    const s = S;
    const cur = lastOf(s);
    setSetting(other(cur ? cur.setting : s.setting));
    show("shop", true);
    if (start) later(run, 250);
  }

  function newPurchase() {
    const s = S;
    if (s.ctx.onNewPurchase) s.ctx.onNewPurchase();
    else if (window.Leash && typeof Leash.newPurchase === "function") Leash.newPurchase();
    else location.reload();
  }

  // C: the honest page from the same shop, under Leash, run here without leaving screen 7. A demo shortcut:
  // the same words a user would type, verified at Stripe and approved for them (the column says so).
  async function cleanRun() {
    const s = S;
    const clean = cleanFor(s);
    if (!clean || (s.clean && s.clean.busy) || fixtureOn()) return;
    const job = s.clean = { sid: clean.id, busy: true, text: "Reading the words", es: null };
    const step = (t) => { job.text = t; if (S === s && s.view === "result") renderResult(false); };
    step("Reading the words");
    try {
      const { mandate } = await api("/api/mandate", { method: "POST", body: JSON.stringify({ sentence: clean.task }) });
      step("Checking the shop at Stripe");
      await api(`/api/mandate/${encodeURIComponent(mandate.id)}/verify`, { method: "POST", body: "{}" }).catch(() => null);
      step("Approving the rules");
      const ap = await api(`/api/mandate/${encodeURIComponent(mandate.id)}/approve?scenario=${encodeURIComponent(clean.id)}`,
        { method: "POST", body: JSON.stringify({ confirm_new: true }) });
      if (S !== s) return;
      const scope = { mandate: ap.mandate, approve: ap, cfg: s.cfg, balance: Number(ap.balance ?? s.cfg.balance), replay: s.replay };
      const run = newRun(scope, { setting: "leash", sc: clean, attack: false, clean: true });
      step("The agent is shopping");
      const replay = !!s.cfg.static || ((s.cfg.replays || []).includes(clean.id) && s.replay);
      const qs = new URLSearchParams({ mandate: ap.mandate.id, scenario_id: clean.id, setting: "leash", replay: replay ? 1 : 0 });
      await new Promise((resolve, reject) => {
        const es = job.es = new EventSource(`/api/run?${qs}`);
        let n = 0;
        es.onmessage = (m) => {
          const ev = JSON.parse(m.data);
          apply(run, ev);
          if (ev.type === "step") step(ev.action === "pay" ? `The agent pays ${eur(ev.args.amount)}` : `The agent is shopping · step ${++n}`);
          if (ev.type === "payment") step(ev.paid ? "Paid: waiting for Stripe" : "Refused");
          if (ev.type === "done") { es.close(); resolve(); }
        };
        es.onerror = () => { es.close(); run.done ? resolve() : reject(new Error("The run stopped.")); };
      });
      const res = summarize(run);
      H.clean[s.sc.id] = res;
      save();
      job.busy = false;
      if (S === s) { if (s.view === "result") renderResult(false); registerKeys(); }
    } catch (e) {
      job.busy = false; job.error = e.message;
      if (S === s && s.view === "result") renderResult(false);
    }
  }

  // ---------------- keys ----------------
  // On document, before the shell's window listener: a key we act on is claimed with preventDefault().
  // With the shell present, Enter / arrows / N / Esc-to-start are its own; without it (dev.html) we map them.
  function onKey(e) {
    const s = S;
    if (!s || !s.root || e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
    if (s.el.offsetParent === null && !s.el.getClientRects().length) return;  // the host is hidden: not our screen
    const t = e.target;
    if (t && t.matches && t.matches("textarea, input:not([type=checkbox]), select, [contenteditable]")) return;
    const shell = !!(window.Leash && window.Leash.screen);
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const take = () => { e.preventDefault(); e.stopPropagation(); };
    if (s.view === "shop") {
      const icept = q(".lr-icept");
      if (k === "1" || k === "2" || k === "3" || k === "4") { take(); setSetting({ 1: "none", 2: "bank", 3: "leash", 4: "guard" }[k]); }
      else if (k === "r") { take(); run(); }
      else if (k === "v") { take(); toggleTab(); }
      else if (k === "z") { take(); toggleZoom(); }
      else if (k === "i") { take(); toggleIntercept(); }
      else if (k === "l" && (s.lie || canInvestigate(s))) { take(); openHides(); }
      else if (k === "f" && canInvestigate(s)) { take(); investigate(); }
      else if (k === "h" && toggleReveal()) take();
      else if (k === "d" && s.lastPayment) {
        take();
        if (icept.hidden) { toggleIntercept(true); const dd = q(".lr-icept .lr-details"); if (dd && dd.hidden) toggleDetails(); }
        else toggleDetails();
      }
      else if (k === "Escape") { if (hideIntercept() || closeHides() || hideLie()) take(); }
      else if ((k === "Enter" || k === "ArrowRight") && (!shell || (icept && !icept.hidden))) {
        take();
        if (lastOf(s) && !s.active) show("result", true);
      }
    } else {
      if (k === "ArrowLeft") { take(); show("shop", true); }
      else if (k === "r") { take(); runAgain(true); }
      else if (k === "c") { take(); cleanRun(); }
      else if (k === "1" || k === "3") { take(); setSetting(k === "1" ? "none" : "leash"); show("shop", true); }
      else if (!shell && (k === "Enter" || k === "ArrowRight")) take();
      else if (!shell && k === "n") { take(); newPurchase(); }
    }
  }

  return {
    mount, unmount, show,
    run: () => run(),
    history: () => JSON.parse(JSON.stringify(H)),
    clearHistory: () => { H.runs = {}; H.clean = {}; save(); },
  };
})();
