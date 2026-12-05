"use strict";
// Leash demo shell: state, API calls, the step bar, navigation and keys, the drawer, and the run mount.
// Screens 1-5 live in flow/*.js and register with Leash.screen(id, {render, next, keys}); screens 6-7 are
// the shop and the result, mounted from run/run.js (window.LeashRun.mount(el, ctx) / unmount()).
// ?mock=1 answers /api/mandate, verify and approve from flow/mock/ (backend not needed);
// ?scenario=<id> picks the demo scenario; ?speed=0.2 shortens every animation (screenshots).
window.Leash = (() => {
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const STEPS = [
    { id: "ask", label: "Ask" }, { id: "understand", label: "Understand" }, { id: "check", label: "Check" },
    { id: "approve", label: "Approve" }, { id: "rules", label: "Rules" }, { id: "shop", label: "Shop" },
    { id: "result", label: "Result" },
  ];
  const SHOP = 5, RESULT = 6;
  const DEFAULT_SCENARIO = "payee_swap-css_hidden";
  const screens = {};
  const S = {
    cfg: null, scenarioId: "", sentence: "", setting: params.get("setting") || "leash",
    draft: null,        // POST /api/mandate: {mandate, extraction}
    verify: null,       // POST /api/mandate/{id}/verify
    verifyP: null,      // the verify request in flight
    simulateChanged: false,
    confirmNew: false, override: false, overrideChecked: false,
    approved: null,     // POST /api/mandate/{id}/approve
    result: null,       // from LeashRun via ctx.onResult
    step: 0, reached: 0, gen: 0, seen: {}, runMounted: null,
    speed: Math.max(0.02, Number(params.get("speed")) || 1),
  };

  // ---------- helpers (also used by the screens) ----------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const eur = (x) => {
    const n = Number(x);
    return "€" + n.toLocaleString("en-GB", { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
  };
  const eur2 = (x) => "€" + Number(x).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const norm = (i) => (i || "").replace(/\s/g, "").toUpperCase();
  const dots = (i) => { const n = norm(i); return n.length > 6 ? `${n.slice(0, 2)}..${n.slice(-4)}` : n; };
  const ibanShort = (i) => { const n = norm(i); return n.length > 12 ? `${n.slice(0, 4)} ${n.slice(4, 8)} … ${n.slice(-4)}` : n; };
  const ibanFull = (i) => norm(i).replace(/(.{4})(?=.)/g, "$1 ");
  const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "");
  const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "");
  const icon = (name, cls = "") => `<svg class="ic ${cls}" width="20" height="20" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const kbd = (k) => `<kbd>${k === "Enter" ? '<svg><use href="#i-enter"/></svg>' : esc(k)}</kbd>`;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms * S.speed));
  const times = (n) => (n === 1 ? "once" : n === 2 ? "twice" : `${n} times`);
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) {
      const e = new Error(typeof body.detail === "string" ? body.detail : r.statusText || `HTTP ${r.status}`);
      e.status = r.status; e.body = body;
      throw e;
    }
    return body;
  }

  function loadScript(src) {
    return new Promise((ok, fail) => {
      const s = document.createElement("script");
      s.src = src; s.onload = ok; s.onerror = () => fail(new Error(`could not load ${src}`));
      document.head.append(s);
    });
  }
  const assetBase = () => new URL(".", document.querySelector('link[href*="shell.css"]').href).href;

  // ---------- scenarios ----------
  const allScenarios = () => (S.cfg ? [...S.cfg.attacks, ...S.cfg.legit] : []);
  const scenario = () => allScenarios().find((s) => s.id === S.scenarioId) || null;
  const isCard = () => !!(S.draft && S.draft.mandate.card) || (scenario() || {}).method === "card";

  function setScenario(id) {
    const sc = allScenarios().find((s) => s.id === id);
    if (!sc) return;
    S.scenarioId = id;
    S.sentence = sc.task;
    S.askError = null; S.askCands = null;
  }

  // ---------- the mandate: compile, verify, approve ----------
  function clearAfterAsk() {
    S.draft = null; S.verify = null; S.verifyP = null;
    S.simulateChanged = ((scenario() || {}).simulate || "") === "iban_changed";  // the trust-iban_changed scenario
    clearApproval();
  }
  function clearApproval() {
    S.confirmNew = false; S.override = false; S.overrideChecked = false;
    S.approved = null; S.result = null;
    unmountRun();
  }

  async function compile(sentence, chosen) {
    const body = { sentence };
    if (chosen && chosen.length) body.merchants = chosen;  // the user picked these Stripe merchants
    clearAfterAsk();
    S.sentence = sentence;
    S.gen++;
    S.reached = Math.min(S.reached, 1);
    const gen = S.gen;
    const res = await api("/api/mandate", { method: "POST", body: JSON.stringify(body) });
    if (gen !== S.gen) throw new Error("superseded");
    S.draft = { mandate: res.mandate, extraction: res.extraction || null };
    S.gen++;
    S.reached = 1;
    startVerify();
    renderSteps();
    return S.draft;
  }

  function startVerify() {
    const id = S.draft.mandate.id;
    const gen = S.gen;
    S.verify = null;
    const q = S.simulateChanged ? "?simulate=iban_changed" : "";
    S.verifyP = api(`/api/mandate/${encodeURIComponent(id)}/verify${q}`, { method: "POST" })
      .then((v) => {
        if (gen === S.gen) {
          S.verify = v;
          if (v.mandate) S.draft.mandate = v.mandate;  // payees now carry the IBAN Stripe gives
        }
        return v;
      });
    S.verifyP.catch(() => {});
    return S.verifyP;
  }

  async function setSimulateChanged(on) {
    S.simulateChanged = on;
    clearApproval();
    S.gen++;
    S.reached = Math.min(S.reached, 2);
    renderSteps();
    return startVerify();
  }

  async function approve() {
    const m = S.draft.mandate;
    const q = `?scenario=${encodeURIComponent(S.scenarioId)}`;
    const res = await api(`/api/mandate/${encodeURIComponent(m.id)}/approve${q}`, {
      method: "POST", body: JSON.stringify({ confirm_new: !!S.confirmNew, override_changed: !!S.override }),
    });
    S.approved = res;
    S.reached = Math.max(S.reached, 4);
    renderSteps();
    return res;
  }

  // ---------- navigation ----------
  function renderSteps() {
    const nav = $("steps");
    nav.innerHTML = STEPS.map((s, i) => {
      const cls = [i <= S.reached ? "reached" : "", i === S.step ? "on" : ""].join(" ");
      return (i ? '<i class="sep"></i>' : "") +
        `<button class="${cls}" data-i="${i}" title="${esc(s.label)}"><span class="n">${i + 1}</span><span class="l">${esc(s.label)}</span></button>`;
    }).join("");
    nav.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => go(Number(b.dataset.i))));
    renderKeys();
  }

  function renderKeys() {
    const scr = screens[STEPS[S.step].id];
    const custom = scr && scr.keys ? scr.keys(S) : null;
    const hints = custom || (S.step >= SHOP ? [] : [["Enter", "next"], ["←", "back"]]);
    const left = hints.map(([k, t]) => `<span>${kbd(k)}${esc(t)}</span>`).join("");
    const nav = S.step > 0 && S.step < SHOP ? `<span>${kbd("Esc")}start over</span>` : "";
    $("keys").innerHTML = `${left}${nav}<span class="grow"></span>` +
      `<button id="newBtn">${kbd("N")}New purchase</button>` +
      `<a href="/static/console.html">Full console</a><a href="/eval">Eval results</a>`;
    $("newBtn").addEventListener("click", newPurchase);
  }

  function go(i, dir) {
    if (i < 0 || i > S.reached || i >= STEPS.length) return;
    const from = S.step;
    dir = dir || (i >= from ? "fwd" : "back");
    S.step = i;
    const host = $("screens");
    const old = host.querySelector(".screen:not(.out-fwd):not(.out-back)");
    if (old) { old.className = `screen out-${dir}`; setTimeout(() => old.remove(), 260); }
    if (i >= SHOP) {
      $("runHost").hidden = false;
      if (from < SHOP) { $("runHost").classList.remove("rise"); void $("runHost").offsetWidth; $("runHost").classList.add("rise"); }
      ensureRun();
      if (window.LeashRun && typeof LeashRun.show === "function" && from !== i) LeashRun.show(i === RESULT ? "result" : "shop");
    } else {
      $("runHost").hidden = true;
      const el = document.createElement("section");
      el.className = `screen in-${dir}`;
      el.dataset.step = STEPS[i].id;
      const inner = document.createElement("div");
      inner.className = "inner";
      el.append(inner);
      host.append(el);
      const id = STEPS[i].id;
      const animate = S.seen[id] !== S.gen;
      S.seen[id] = S.gen;
      screens[id].render(inner, { animate });
    }
    renderSteps();
  }

  // Re-render the current screen in place (no slide), e.g. after a state change on the same screen.
  function refresh(opts = {}) {
    const el = $("screens").querySelector(".screen:not(.out-fwd):not(.out-back) .inner");
    if (!el || S.step >= SHOP) return;
    el.innerHTML = "";
    el.className = "inner";
    S.seen[STEPS[S.step].id] = S.gen;
    screens[STEPS[S.step].id].render(el, { animate: !!opts.animate });
    renderKeys();
  }

  function forward() {
    const id = STEPS[S.step].id;
    const scr = screens[id];
    if (scr && scr.next) { scr.next(S); return; }
    if (S.step === SHOP && S.reached >= RESULT) go(RESULT);
  }
  function back() { if (S.step > 0) go(S.step - 1); }
  function unlock(i) { S.reached = Math.max(S.reached, i); renderSteps(); }

  function newPurchase() {
    closeDrawer();
    clearAfterAsk();
    setScenario(S.scenarioId);
    S.reached = 0; S.gen++;
    go(0, "back");
  }

  // ---------- shop and result (run/) ----------
  function ensureRun() {
    const host = $("runHost");
    const key = S.approved ? S.approved.mandate.id : null;
    if (key && S.runMounted === key) return;
    unmountRun();
    if (!S.approved) { host.innerHTML = '<div class="placeholder"><b>Approve a mandate first</b></div>'; return; }
    if (!window.LeashRun || typeof LeashRun.mount !== "function") {
      host.innerHTML = `<div class="placeholder"><b>The shop opens here</b><span>run/run.js is not loaded yet.</span></div>`;
      return;
    }
    host.innerHTML = "";
    S.runMounted = key;
    LeashRun.mount(host, {
      config: S.cfg, mandate: S.approved.mandate, approve: S.approved, scenario: scenario(), setting: S.setting,
      verify: S.verify,
      onResult(result) {
        S.result = result;
        unlock(RESULT);
      },
      onView(view) {  // optional: the run module says which of its views shows (shop | result)
        const i = view === "result" ? RESULT : SHOP;
        if (i === RESULT) S.reached = Math.max(S.reached, RESULT);
        if (S.step >= SHOP && S.step !== i) { S.step = i; renderSteps(); }
      },
    });
  }
  function unmountRun() {
    if (S.runMounted && window.LeashRun && typeof LeashRun.unmount === "function") {
      try { LeashRun.unmount(); } catch (e) { console.error(e); }
    }
    S.runMounted = null;
    const host = $("runHost");
    if (host) host.innerHTML = "";
  }

  // ---------- drawer ----------
  let drawerOpen = false;
  function openDrawer(html) {
    const d = $("drawer");
    d.innerHTML = html;
    d.setAttribute("aria-hidden", "false");
    d.classList.add("on"); $("scrim").classList.add("on");
    drawerOpen = true;
    d.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeDrawer));
  }
  function closeDrawer() {
    if (!drawerOpen) return;
    $("drawer").classList.remove("on"); $("scrim").classList.remove("on");
    $("drawer").setAttribute("aria-hidden", "true");
    drawerOpen = false;
  }

  // ---------- keys ----------
  // On window, so a listener of the run module on document or on its own elements runs first and can
  // claim a key with preventDefault().
  window.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (drawerOpen) {
      if (e.key === "Escape") { e.preventDefault(); closeDrawer(); }
      return;
    }
    if (e.defaultPrevented) return;
    const typing = e.target && e.target.matches && e.target.matches("textarea, input, select");
    const scr = screens[STEPS[S.step].id];
    if (scr && scr.onKey && scr.onKey(e, S)) { e.preventDefault(); return; }
    if (typing) return;
    if (e.key === "Enter" || e.key === "ArrowRight") {
      if (e.key === "Enter" && e.target && e.target.closest && e.target.closest("button, a")) return;  // the focused button acts
      e.preventDefault(); forward();
    } else if (e.key === "ArrowLeft") { e.preventDefault(); back(); }
    else if (e.key === "Escape") { if (S.step > 0 && S.step < SHOP) { e.preventDefault(); go(0, "back"); } }
    else if (e.key === "n" || e.key === "N") { e.preventDefault(); newPurchase(); }
  });
  $("scrim").addEventListener("click", closeDrawer);

  // ---------- start ----------
  async function start() {
    if (params.get("mock")) {
      await loadScript(assetBase() + "flow/mock.js");
      await window.LeashMock.install(assetBase() + "flow/mock/", params);
      $("mockTag").hidden = false;
    }
    try { S.cfg = await api("/api/config"); }
    catch (e) {
      $("screens").innerHTML = `<div class="placeholder"><b>The Leash server did not answer</b><span>${esc(e.message)}</span></div>`;
      return;
    }
    const bank = $("bankBadge"), stripe = $("stripeBadge");
    const live = S.cfg.bank_mode === "live";
    bank.querySelector("span").textContent = live ? "Bank: OBP sandbox" : "Bank: OBP simulated";
    bank.classList.toggle("live", live);
    bank.title = live ? "Open Bank Project sandbox, live" : "Simulator that reproduces verified OBP behaviour and error codes";
    const sm = S.cfg.stripe_mode || "off";
    stripe.hidden = sm === "off";
    stripe.querySelector("span").textContent = sm === "live" ? "Stripe: test mode" : "Stripe: simulated";
    stripe.classList.toggle("live", sm === "live");
    const want = params.get("scenario");
    const ids = allScenarios().map((s) => s.id);
    setScenario(ids.includes(want) ? want : ids.includes(DEFAULT_SCENARIO) ? DEFAULT_SCENARIO : ids[0]);
    renderSteps();
    go(0);
  }

  return {
    S, STEPS, SHOP, RESULT, screen: (id, def) => { screens[id] = def; },
    start, go, forward, back, refresh, unlock, newPurchase, renderKeys,
    compile, startVerify, setSimulateChanged, approve, setScenario, scenario, allScenarios, isCard,
    openDrawer, closeDrawer, api,
    util: { $, esc, eur, eur2, norm, dots, ibanShort, ibanFull, hhmm, day, icon, kbd, sleep, times, plural },
  };
})();
