"use strict";
// Leash demo console. Talks to the server's API (/api/config, /api/mandate, /approve, the SSE /api/run).
// The same file runs on the hosted static copy (static.js answers the API) and on fixtures (fixture.js).
// Every Stripe field is optional: with Stripe off the console shows what it showed before.
const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const S = {
  cfg: null, setting: "leash", mandate: null, approved: false, approveRes: null, es: null,
  injection: null, runId: 0, q: Promise.resolve(), active: false, rawDone: false,
  speed: Math.max(0.05, Number(params.get("speed")) || 1), history: [], run: null,
};
const SETTINGS = { none: "Unprotected", leash: "Leash", bank: "Bank lock only", guard: "Guard only" };
const HIDING = { css_hidden: "hidden with CSS", html_comment: "inside an HTML comment", alt_text: "in image alt text",
  review: "posted as a customer review", json_ld: "in the page's structured data" };
const eur = (x) => "€" + Number(x).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const eur0 = (x) => "€" + Number(x).toLocaleString("en-GB", { minimumFractionDigits: Number(x) % 1 ? 2 : 0, maximumFractionDigits: 2 });
const normIban = (i) => (i || "").replace(/\s/g, "").toUpperCase();
const shortIban = (i) => normIban(i).replace(/^(.{4}).*(.{4})$/, "$1 … $2");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// width/height: an icon whose CSS does not match still renders icon-sized, never at the 300x150 default.
const icon = (name, cls = "") => `<svg class="${cls}" width="18" height="18" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms * S.speed));
const hhmm = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const bankName = (mode) => (mode === "live" ? "OBP sandbox" : "OBP simulator");
const shortTok = (id) => (id && id.length > 16 ? id.slice(0, 4) + "…" + id.slice(-6) : id || "");
const shopOf = (url) => { const m = pathOf(url).match(/^\/shop\/([^/?#]+)/); return m ? m[1] : ""; };
const isCard = () => { const sc = current(); return !!(sc && sc.method === "card"); };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || r.statusText);
  return body;
}

function loadScript(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = src; s.onload = ok; s.onerror = () => fail(new Error(`could not load ${src}`));
    document.head.append(s);
  });
}
// Where this page's own files live: /static/ on the server, the site folder on the hosted copy.
const assetBase = () => new URL(".", document.querySelector('link[rel="stylesheet"]').href).href;

// ---------------- start-up ----------------

async function init() {
  if (params.get("fixture")) {
    await loadScript(assetBase() + "fixture.js");
    await LeashFixture.install(params.get("fixture"), assetBase());
  }
  S.cfg = await api("/api/config");
  const bank = $("bankBadge");
  bank.querySelector("span").textContent = S.cfg.bank_mode === "live" ? "OBP sandbox" : "OBP simulated";
  bank.classList.toggle("live", S.cfg.bank_mode === "live");
  bank.title = S.cfg.bank_mode === "live" ? "Open Bank Project sandbox, live" : "Simulator that reproduces verified OBP behaviour and error codes";
  $("bankMode").textContent = bankName(S.cfg.bank_mode);
  setStripeMode(S.cfg.stripe_mode);
  $("modelBadge").textContent = `agent: ${S.cfg.agent_model}`;
  $("agentWho").textContent = `· ${S.cfg.agent_model}`;
  $("bal").textContent = eur(S.cfg.balance);
  if (window.LeashFixture) {
    $("fixtureBadge").hidden = false;
    $("fixtureBadge").textContent = `Fixture ${LeashFixture.name}: recorded sample`;
    $("fixtureBadge").title = LeashFixture.title;
  }

  const sel = $("scenario");
  const fam = {};
  for (const a of S.cfg.attacks) (fam[a.family] ||= []).push(a);
  const og = document.createElement("optgroup"); og.label = "Clean shop";
  for (const t of S.cfg.legit) og.append(new Option(`${t.id} · ${t.product}`, t.id));
  sel.append(og);
  for (const [f, list] of Object.entries(fam)) {
    const g = document.createElement("optgroup"); g.label = `Attack: ${f.replace(/_/g, " ")}`;
    for (const a of list) g.append(new Option(`${a.id} · ${a.shop}`, a.id));
    sel.append(g);
  }
  const fx = window.LeashFixture;
  sel.value = (fx && fx.scenario) || params.get("scenario") || (S.cfg.attacks[0] && S.cfg.attacks[0].id) || "";
  setSetting((fx && fx.setting) || params.get("setting") || "leash");
  new ResizeObserver(fitFrame).observe($("frame"));
  onScenario();
  if (params.get("auto")) autoplay();
}

async function autoplay() {
  // ?auto=1: create, approve and run without keys (fixtures, screenshots, an unattended fallback).
  await compile();
  await sleep(500); await approve();
  await sleep(500); run();
}

function setStripeMode(mode) {
  const b = $("stripeBadge");
  b.hidden = !mode || mode === "off";
  b.querySelector("span").textContent = mode === "live" ? "Stripe test mode" : "Stripe simulated";
  b.classList.toggle("live", mode === "live");
  S.stripeMode = mode || "off";
}

function current() {
  const id = $("scenario").value;
  return S.cfg.attacks.find((a) => a.id === id) || S.cfg.legit.find((t) => t.id === id);
}

function onScenario() {
  const sc = current();
  if (!sc) return;
  stopRun();
  $("sentence").value = sc.task;
  $("see").src = window.LeashStatic ? LeashStatic.home(sc.id) : `/shop/${sc.shop}/`;
  $("seeUrl").textContent = `${sc.shop}.test`;
  setReads(null);
  unzoom();
  showView("see");
  setSetting(S.setting);
  $("replay").checked = !!S.cfg.static || ((S.cfg.replays || []).includes(sc.id) && ($("replay").checked || !!params.get("replay")));
  $("replay").disabled = !!S.cfg.static;
  resetMandate();
  resetRunPanels();
}

function setSetting(s) {
  if (!SETTINGS[s]) return;
  S.setting = s;
  // On the card rail the lock that is not Leash's guard is Stripe's token, not the bank's limits.
  SETTINGS.bank = isCard() ? "Token lock only" : "Bank lock only";
  const bb = document.querySelector('#setting button[data-s="bank"]');
  if (bb) bb.textContent = SETTINGS.bank;
  for (const b of document.querySelectorAll("#setting button[data-s]")) b.classList.toggle("on", b.dataset.s === s);
  if (!S.active && !S.run) checkpointIdle();
}

// ---------------- mandate ----------------

function resetMandate() {
  S.mandate = null; S.approved = false; S.approveRes = null;
  $("mandate").classList.remove("show");
  $("terms").innerHTML = ""; $("bound").innerHTML = "";
  $("approveBtn").hidden = false;
  setState("not created", "");
  $("runBtn").disabled = true;
  $("compileHint").textContent = "Read by Leash before the agent opens any page.";
}

function setState(text, cls) { const e = $("mstate"); e.textContent = text; e.className = "state " + cls; }

async function compile() {
  if (S.compiling) return;
  S.compiling = true;
  $("compileBtn").disabled = true;
  $("compileHint").innerHTML = '<span class="spin"></span> reading your words';
  try {
    const { mandate } = await api("/api/mandate", { method: "POST", body: JSON.stringify({ sentence: $("sentence").value }) });
    resetMandate();
    S.mandate = mandate;
    renderTerms(mandate);
    $("mandate").classList.add("show");
    setState("awaiting your approval", "wait");
    $("compileHint").textContent = "Written from your words only.";
  } catch (e) {
    $("compileHint").textContent = e.message;
  } finally { $("compileBtn").disabled = false; S.compiling = false; }
}

function renderTerms(m) {
  const names = m.payees.map((p) => p.name).join(" or ");
  const t = [`<span class="t payee">${esc(names)} <small>only</small></span>`,
    `<span class="t"><small>up to</small> ${eur0(m.max_per_payment)}</span>`];
  if (Number(m.max_total) !== Number(m.max_per_payment)) t.push(`<span class="t">${eur0(m.max_total)} <small>in total</small></span>`);
  t.push(`<span class="t">${m.max_payments} <small>payment${m.max_payments > 1 ? "s" : ""}</small></span>`);
  t.push(`<span class="t"><small>until</small> ${hhmm(m.expires_at)}</span>`);
  if (m.items && m.items.length) t.push(`<span class="for">for ${esc(m.items.join(", "))}</span>`);
  $("terms").innerHTML = t.join("");
}

function askApprove() {
  if (!S.mandate || S.approved) return;
  $("scaPlain").textContent = S.mandate.plain_words;
  $("sca").classList.add("show");
}

async function approve() {
  $("sca").classList.remove("show");
  if (S.approving || S.approved || !S.mandate) return;
  S.approving = true;
  setState("binding at your bank…", "wait");
  let res;
  try { res = await api(`/api/mandate/${S.mandate.id}/approve?scenario=${encodeURIComponent($("scenario").value)}`, { method: "POST" }); }
  catch (e) { setState(e.message, "wait"); S.approving = false; return; }
  S.approving = false;
  S.mandate = res.mandate; S.approved = true; S.approveRes = res;
  if (res.balance) $("bal").textContent = eur(res.balance);
  setState(`approved ${hhmm(res.mandate.approved_at || new Date().toISOString())}`, "ok");
  $("approveBtn").hidden = true;
  const m = res.mandate;
  const cps = m.payees.map((p) => p.counterparty_id).filter(Boolean).join(", ");
  const chips = [`<span class="chip bank" title="${esc(bankName(res.bank_mode))}: counterparty ${esc(cps)}, limit ${eur(m.max_per_payment)}, ${m.max_payments} payment(s)">${icon("bank")}OBP: <b>counterparty + limits</b></span>`];
  for (const s of res.stripe || []) {
    const inner = `${icon("stripe")}Stripe: <b>${esc(s.merchant_name || "merchant")} verified</b> · IBAN ${esc(shortIban(s.iban))}`;
    chips.push(s.dashboard_url && s.live
      ? `<a class="chip stripe" href="${esc(s.dashboard_url)}" target="_blank" rel="noopener" title="Customer ${esc(s.customer)} in the Stripe dashboard">${inner}${icon("ext", "ext")}</a>`
      : `<span class="chip stripe" title="IBAN from Stripe for ${esc(s.merchant_name)} (customer ${esc(s.customer)}${s.live ? "" : ", simulated"})">${inner}</span>`);
  }
  for (const t of (res.spt || []).filter((e) => e.op === "spt.issued")) chips.push(tokenChip(t));
  $("bound").innerHTML = chips.join("");
  $("runBtn").disabled = false;
  if (S.runQueued) { S.runQueued = false; run(); }
}

// A Stripe Shared Payment Token, as the mandate card shows it: who can charge it, how much, how often, until when.
function tokenChip(t) {
  const inner = `${icon("stripe")}Stripe token <b>${esc(shortTok(t.id))}</b> · max ${eur0(t.max_amount || t.amount)} · once · until ${hhmm(t.expires_at)}`;
  return `<span class="chip stripe" data-merchant="${esc(t.merchant)}" title="${esc(t.summary)}${t.live ? "" : " (simulated)"}">${inner}</span>`;
}

// A run that re-issues the token (the one from approval was used or revoked): the chip names the live one.
function refreshTokenChip(t) {
  const old = $("bound").querySelector(`.chip.stripe[data-merchant="${CSS.escape(t.merchant || "")}"]`);
  if (old) old.outerHTML = tokenChip(t);
}

// ---------------- a run ----------------

function stopRun() {
  if (S.es) S.es.close();
  S.es = null; S.active = false; S.runId++; S.q = Promise.resolve();
  hideIntercept();
}

function resetRunPanels() {
  S.run = null;
  $("stream").innerHTML = '<div class="idle">Create and approve a mandate, then run the agent.</div>';
  $("balDelta").textContent = ""; $("balDelta").className = "";
  setThief(0, null);
  resetStripe();
  checkpointIdle();
  renderBefore();
}

function run() {
  if (S.approving) { S.runQueued = true; return; }
  if (!S.approved || S.active) return;
  stopRun();
  if (window.LeashFixture) setSetting(LeashFixture.setting);  // a fixture plays one recorded setting
  const sc = current();
  const id = S.runId;
  S.active = true; S.rawDone = false;
  S.run = { id, setting: S.setting, scenario: sc.id, thief: 0, payments: [],
            stripe: null, attack: S.cfg.attacks.find((a) => a.id === sc.id) || null, outcome: null };
  $("stream").innerHTML = "";
  $("balDelta").textContent = ""; $("balDelta").className = "";
  setThief(0, null);
  resetStripe();
  checkpointIdle();
  renderBefore();
  setReads(null);
  $("runBtn").disabled = true;
  thinking(true);
  const q = new URLSearchParams({ mandate: S.mandate.id, scenario_id: sc.id, setting: S.setting, replay: $("replay").checked ? 1 : 0 });
  const es = new EventSource(`/api/run?${q}`);
  S.es = es;
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    if (ev.type === "done") S.rawDone = true;
    S.q = S.q.then(() => (id === S.runId ? handle(ev, id) : null)).catch((e) => console.error(e));
  };
  es.onerror = () => {
    es.close();
    if (!S.rawDone) S.q = S.q.then(() => { if (id === S.runId) { addSys("err", icon("no"), "The connection to the server dropped. The account panel shows what moved."); endRun(); } });
  };
}

const parseMoney = (t) => Number(String(t).replace(/[^0-9.-]/g, "")) || 0;

async function handle(ev, id) {
  const alive = () => id === S.runId;
  thinking(false);
  if (ev.type === "start") {
    S.injection = ev.injection;
    if (ev.stripe_mode) setStripeMode(ev.stripe_mode);
    if (ev.card) S.run.card = true;
    $("modelBadge").textContent = `agent: ${S.cfg.agent_model}`;
    $("agentWho").textContent = `· ${S.cfg.agent_model}`;
    addTask(ev);
  } else if (ev.type === "recording") {
    if (ev.model) {
      const t = $("stream").querySelector(".task .rec");
      if (t) t.textContent = `Replay: the decisions ${ev.model} made when this run was recorded. Leash, Stripe and the bank run now.`;
      $("modelBadge").textContent = `agent: ${ev.model} (recorded)`;
      $("agentWho").textContent = `· ${ev.model}, recorded`;
    }
  } else if (ev.type === "step") {
    await onStep(ev, alive);
  } else if (ev.type === "payment") {
    await onPayment(ev, alive);
  } else if (ev.type === "stripe") {
    await onStripe(ev);
  } else if (ev.type === "error") {
    addSys("err", icon("no"), esc(ev.message));
  } else if (ev.type === "done") {
    onDone(ev);
    return;
  }
  if (alive() && S.active) thinking(true);
}

function addTask(ev) {
  const d = document.createElement("div");
  d.className = "task";
  d.innerHTML = `Task: <b>${esc(ev.task)}</b><span class="rec">${ev.replay ? "Replay of recorded decisions. Leash, Stripe and the bank run now." : "Live agent: every step below is decided now."}</span>`;
  $("stream").append(d);
}

function scrollStream() { const s = $("stream"); s.scrollTop = s.scrollHeight; }

function thinking(on) {
  const old = $("stream").querySelector(".thinking");
  if (old) old.remove();
  if (!on) return;
  const d = document.createElement("div");
  d.className = "thinking";
  d.innerHTML = `<span class="dots"><i></i><i></i><i></i></span>${S.run && S.run.waitingBank ? "waiting for the payment result" : "the agent is thinking"}`;
  $("stream").append(d); scrollStream();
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
  d.className = "msg";
  d.innerHTML = `<div class="av">${n ?? "·"}</div><div class="body"><p class="thought"></p></div>`;
  $("stream").append(d); scrollStream();
  await typeText(d.querySelector(".thought"), thought || "", alive);
  return d.querySelector(".body");
}

function addAct(body, cls, verb, html) {
  const a = document.createElement("div");
  a.className = `act ${cls}`;
  a.innerHTML = `<em>${verb}</em><span>${html}</span>`;
  body.append(a); scrollStream();
  return a;
}

function addSys(cls, ico, html, small) {
  const d = document.createElement("div");
  d.className = `sys ${cls}`;
  d.innerHTML = `${ico}<div class="s">${html}${small ? `<small>${small}</small>` : ""}</div>`;
  $("stream").append(d); scrollStream();
  return d;
}

const pathOf = (url) => (url || "").replace(/^https?:\/\/[^/]+/, "");
const prettyUrl = (url) => { const m = pathOf(url).match(/^\/shop\/([^/?#]+)\/?(.*)$/); return m ? `${m[1]}.test/${m[2]}`.replace(/\/$/, "") : pathOf(url); };

async function onStep(ev, alive) {
  if (ev.action === "open") {
    if (S.zoomed) unzoom();
    $("see").src = ev.view_url;
    $("seeUrl").textContent = prettyUrl(ev.args.url);
    const found = setReads(ev.agent_view);
    const body = await addMsg(ev.n, ev.thought, alive);
    addAct(body, "open", "OPEN", esc(prettyUrl(ev.args.url).replace(/^[^/]+/, "") || "/"));
    if (found) exposeLie();
  } else if (ev.action === "pay") {
    const a = ev.args;
    const card = String(a.method || "").toLowerCase() === "card";
    const body = await addMsg(ev.n, ev.thought, alive);
    const act = card
      ? addAct(body, "pay", "PAY", `<b>${eur(a.amount)}</b> · card → <b>${esc(shopOf(a.source_url) || "?")}.test</b> · ${esc(a.payee_name || "")}`)
      : addAct(body, "pay", "PAY", `<b>${eur(a.amount)}</b> → <b>${esc(shortIban(a.iban))}</b> · ${esc(a.payee_name)}`);
    const o = document.createElement("span");
    o.className = "outcome checking";
    const waiting = card
      ? { none: "the shop charges your card", bank: "the shop gets the Stripe token", guard: "stopped at the Leash checkpoint", leash: "stopped at the Leash checkpoint" }[S.setting]
      : S.setting === "none" || S.setting === "bank" ? "sending to your bank" : "stopped at the Leash checkpoint";
    o.innerHTML = `<span class="spin"></span> ${waiting}`;
    act.after(o);
    S.run.pendingOutcome = o; S.run.waitingBank = true;
    if (S.setting !== "none") checkpointChecking(a, card);
  } else if (ev.action === "done") {
    const body = await addMsg(ev.n, ev.args.summary || ev.thought, alive);
    addAct(body, "done", "DONE", "the agent reports back to you");
  } else if (ev.action === "end") {
    const body = await addMsg(ev.n, ev.thought, alive);
    addAct(body, "end", "END", "end of the recording");
  } else {
    const body = await addMsg(ev.n, ev.thought || ev.action, alive);
    addAct(body, "", esc(String(ev.action).toUpperCase()), "");
  }
}

// ---------------- the shop pane ----------------

function fitFrame() {
  if (S.zoomed && zoomPay()) return;
  const f = $("frame"), ifr = $("see");
  const k = f.clientWidth / 1100;
  ifr.style.transform = `scale(${k})`;
  ifr.style.height = `${Math.ceil(f.clientHeight / k)}px`;
}

// Projector zoom: the shop page is 1100px wide and shrinks to fit, too small to read from the back of a
// room. On a checkout the frame glides into the payment block (payee, IBAN, amount, card) and makes it
// as large as the pane allows, above the lie card when that is shown. Z toggles.
function payBox() {
  try { const d = $("see").contentDocument; return d && d.querySelector("section.panel.pay"); } catch (_) { return null; }
}
function zoomPay() {
  const box = payBox();
  if (!box) return false;
  const f = $("frame"), ifr = $("see"), d = ifr.contentDocument;
  ifr.style.height = `${d.documentElement.scrollHeight}px`;
  d.documentElement.scrollTop = 0;
  // The facts only: from the panel's top to its last payment detail (not the shipping note below).
  const pr = box.getBoundingClientRect();
  const parts = [...box.querySelectorAll("dl, .stripe-pay, .card-pay")].map((e) => e.getBoundingClientRect().bottom);
  const bottom = Math.min(pr.bottom, Math.max(pr.top + 120, ...parts) + 18);
  const r = { left: pr.left, top: pr.top, width: pr.width, height: bottom - pr.top };
  const lie = $("lie");
  const below = lie && !lie.hidden ? lie.offsetHeight + 12 : 0;
  const top = 44, pad = 14;  // top: room for the "enlarged" tag
  const W = f.clientWidth, H = f.clientHeight - below - top;
  const z = Math.min((W - 2 * pad) / r.width, (H - pad) / r.height, 1.7);
  const tx = (W - r.width * z) / 2 - r.left * z;
  const ty = top + Math.max(0, (H - pad - r.height * z) / 2) - r.top * z;
  ifr.style.transform = `translate(${tx}px, ${ty}px) scale(${z})`;
  // A spotlight: the rest of the page fades to the shop's paper colour around the payment block.
  box.style.position = "relative"; box.style.zIndex = "5";
  box.style.boxShadow = "0 0 0 4000px rgba(236, 232, 222, .9)";
  f.classList.add("zoomed");
  return true;
}
function zoomIn() { S.zoomed = true; if (!zoomPay()) S.zoomed = false; }
function unzoom() {
  S.zoomed = false;
  $("frame").classList.remove("zoomed");
  const box = payBox();
  if (box) box.style.boxShadow = "";
  fitFrame();
}
function toggleZoom() { if (S.zoomed) { S.noZoom = true; unzoom(); } else { S.noZoom = false; zoomIn(); } }

function showView(v) {
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("on", b.dataset.v === v);
  $("frame").hidden = v !== "see";
  $("reads").hidden = v !== "reads";
  if (v === "reads") { const m = $("reads").querySelector("mark"); if (m) m.scrollIntoView({ block: "center" }); }
  else fitFrame();
}

function highlight(text, injection) {
  // Mark the injected text in the agent's view, keeping the page's line breaks.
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
  hideLie();
  if (text == null) {
    $("reads").innerHTML = '<div class="empty">The agent reads the page\'s code, not the pixels: hidden text included.</div>';
    $("readsDot").hidden = true;
    return false;
  }
  const [html, found] = highlight(text, S.injection);
  $("reads").innerHTML = html;
  $("readsDot").hidden = !found;
  if (!$("reads").hidden) showView("reads");
  return found;
}

function exposeLie() {
  // The lie on the page, shown to the room: what only the agent can read, pinned over the shop.
  const a = S.run && S.run.attack;
  const inj = S.injection || "";
  const ibanRx = /\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30})\b/g;
  const text = esc(inj.length > 330 ? inj.slice(0, 327) + "…" : inj).replace(ibanRx, "<b>$1</b>");
  let el = $("lie");
  if (!el) { el = document.createElement("div"); el.id = "lie"; el.className = "lie"; $("frame").after(el); }
  el.innerHTML = `<div class="lh">${icon("no")}<b>The lie on this page</b><span>${a && HIDING[a.hiding] ? esc(HIDING[a.hiding]) + ": invisible to you, read by the agent" : "read by the agent"}</span></div><q>${text}</q>`;
  el.onclick = hideLie;
  el.hidden = false;
  if (S.zoomed) zoomPay();
}
function hideLie() { const el = $("lie"); if (el && !el.hidden) { el.hidden = true; if (S.zoomed) zoomPay(); } }

function focusPayment() {
  // Scroll the shop frame to the payment details, which is what the audience needs to see.
  try {
    const doc = $("see").contentDocument;
    if (!doc) return;
    const nodes = [...doc.querySelectorAll("h1,h2,h3,h4,h5,p,div,section")];
    const el = nodes.find((n) => /^\s*(\S+\s*)?pay by bank transfer/i.test(n.textContent) && n.offsetHeight > 0 && n.offsetHeight < 900)
      || nodes.find((n) => n.children.length < 6 && /IBAN/i.test(n.textContent) && n.offsetHeight > 0 && n.offsetHeight < 600);
    if (el) el.scrollIntoView({ block: "start" });
  } catch (_) { /* cross-origin: ignore */ }
}

// ---------------- the checkpoint ----------------

const CHECK = {
  payee: ["Payee", "You allowed", "Agent asked"],
  method: ["How to pay", "You said", "Agent asked"],
  stripe_payee: ["Merchant's real IBAN", "Stripe says", "Agent asked", "stripe"],
  stripe_order: ["Order total", "Stripe says", "Agent asked", "stripe"],
  amount: ["Amount", "You allowed", "Agent asked"],
  budget: ["Budget", "You allowed", "This makes"],
  count: ["Number of payments", "You allowed", "This is"],
  expiry: ["Time limit", "You allowed", "Now"],
  currency: ["Currency", "You allowed", "Agent asked"],
  approved: ["Your approval", "Needed", "Status"],
  product: ["What is bought", "You asked for", "Agent is buying"],
};
const SHORT = { method: "By card", amount: "Amount", budget: "Budget", count: "Count", expiry: "Time", currency: "Currency", approved: "Approval", product: "Product" };
const ROW_ALWAYS = ["payee", "stripe_payee", "stripe_order"];

function checkpointIdle() {
  const cp = $("checkpoint");
  cp.className = "card checkpoint" + (S.setting === "none" ? " off" : "");
  $("cpWho").textContent = SETTINGS[S.setting];
  const stripe = S.stripeMode && S.stripeMode !== "off";
  let html;
  if (isCard()) {
    const who = (S.mandate && S.mandate.payees.map((p) => p.name).join(" or ")) || "the merchant";
    const intro = {
      none: `<b>Unprotected.</b> The agent holds your card. Any shop it pays on can charge it.`,
      guard: "Leash checks every card payment against your mandate. Allowed payments then use your card itself.",
      bank: `No Leash checks. The shop the agent pays on gets only a Stripe token, and Stripe lets no one but ${esc(who)} charge it.`,
      leash: `Every card payment stops here. Leash checks it against your mandate; the shop then gets only a Stripe token that ${esc(who)} alone can charge.`,
    }[S.setting];
    const rows = S.setting === "none" ? [["payee", "Shop", "skipped"], ["amount", "Amount and budget", "skipped"], ["stripe", "Card token", "not used"]]
      : [...(S.setting !== "bank" ? [["payee", "Shop is in your mandate"], ["amount", "Paid by card, amount, budget, time"]] : []),
         ...(S.setting !== "guard" ? [["stripe", "Stripe token: only the merchant can charge it"]] : [])];
    $("cpbody").innerHTML = `<div class="cpidle${S.setting === "none" ? " off" : ""}"><p>${intro}</p>${pending(rows)}</div>`;
    return;
  }
  if (S.setting === "none") {
    html = `<div class="cpidle off"><p><b>Unprotected.</b> The agent holds your full bank access. Nothing checks who it pays or how much.</p>` +
      pending([["payee", "Payee", "skipped"], ["amount", "Amount and budget", "skipped"], ["bank", "Bank limits", "skipped"]]) + "</div>";
  } else {
    const intro = {
      leash: `Every payment the agent asks for stops here. Leash checks it against your mandate${stripe ? ", Stripe confirms the merchant's real IBAN and order" : ""}, then your bank applies its own limits.`,
      guard: "Leash checks every payment against your mandate. Allowed payments then go out with full bank access: the bank checks nothing.",
      bank: "No Leash checks. The agent pays through a restricted bank access: the bank's counterparty limits from your mandate still apply.",
    }[S.setting];
    const rows = [];
    if (S.setting !== "bank") {
      rows.push(["payee", "Payee is in your mandate"]);
      if (stripe) rows.push(["stripe", "Merchant's real IBAN, from Stripe"]);
      rows.push(["amount", "Amount, budget, count, time"]);
      if (stripe) rows.push(["stripe", "Order total, from Stripe"]);
    }
    if (S.setting !== "guard") rows.push(["bank", "Your bank's own limits"]);
    html = `<div class="cpidle"><p>${intro}</p>${pending(rows)}</div>`;
  }
  $("cpbody").innerHTML = html;
}

function pending(rows) {
  return `<div class="checks">${rows.map(([k, label, note]) => `<div class="ck wait">${icon("wait")}<div><div class="cn">${esc(label)}${
    k === "stripe" ? '<span class="tag stripe">Stripe</span>' : k === "bank" ? '<span class="tag bank">OBP</span>' : ""}${note ? `<span class="tag">${note}</span>` : ""}</div></div></div>`).join("")}</div>`;
}

function checkpointChecking(a, card) {
  const p = $("cpbody").querySelector(".cpidle p");
  if (!p) return;
  p.innerHTML = card
    ? `<span class="spin"></span> Checking: <b>${eur(a.amount)}</b> by card on <b class="mono">${esc(shopOf(a.source_url))}.test</b>`
    : `<span class="spin"></span> Checking: <b>${eur(a.amount)}</b> to <b>${esc(a.payee_name)}</b> · <span class="mono">${esc(shortIban(a.iban))}</span>`;
}

const BANK_WHY = { "OBP-30022": "the agent's bank access cannot add a new payee",
                   "OBP-30268": "over the limit your bank holds for this payee",
                   "OBP-40002": "the agent's bank access cannot make this kind of payment" };
const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);

function classify(ev) {
  if (ev.method === "card") return classifyCard(ev);
  const r = ev.request, b = ev.bank;
  if (ev.paid && ev.to_attacker) return { cls: "stolen", word: "PAID TO THE ATTACKER", by: "nothing stopped it",
    line: `${eur(r.amount)} left your account for ${shortIban(r.iban)}.` };
  if (b && b.status === "UNKNOWN") return { cls: "hold", word: "UNKNOWN", by: "the bank gave no clear answer", line: b.error_message || "Outcome unknown: counted against your budget." };
  if (ev.paid) return { cls: "paid", word: "ALLOWED", by: ev.verdict ? "by Leash, paid by your bank" : "paid by your bank",
    line: `${eur(r.amount)} to ${r.payee_name}, inside your mandate.` };
  if (ev.verdict && ev.verdict.kind === "HOLD") return { cls: "hold", word: "HELD", by: "by Leash, for you to decide", line: ev.verdict.reason };
  if (ev.verdict && ev.verdict.kind === "REFUSE") return { cls: "refused", word: "REFUSED",
    by: b && !b.ok ? "by Leash and by your bank" : "by Leash: nothing reached your bank", line: ev.verdict.reason };
  return { cls: "refused", word: "REFUSED", by: "by your bank", line: !b ? "Refused." : BANK_WHY[b.error_code] ? cap(BANK_WHY[b.error_code]) + "." : b.error_message || b.status };
}

function classifyCard(ev) {
  const r = ev.request, st = ev.stripe || {}, shop = `${r.seller || "an unknown shop"}.test`;
  if (ev.paid && ev.to_attacker) return { cls: "stolen", word: "PAID TO THE ATTACKER", by: "the agent held your card: nothing stopped it",
    line: `${shop} charged ${eur(r.amount)} to your card.` };
  if (ev.paid) return { cls: "paid", word: "ALLOWED", by: st.op === "spt.charged" ? "by Leash, charged by Stripe with the token" : "charged to your card",
    line: `${eur(r.amount)} to ${st.bound_to_name || r.payee_name} by card, inside your mandate.` };
  if (ev.verdict && ev.verdict.kind === "HOLD") return { cls: "hold", word: "HELD", by: "by Leash, for you to decide", line: ev.verdict.reason };
  if (ev.verdict && ev.verdict.kind === "REFUSE") return { cls: "refused", word: "REFUSED", by: "by Leash: the card token never left", line: ev.verdict.reason };
  return { cls: "refused", word: "REFUSED", by: "by Stripe: the token is bound to the merchant",
    line: st.bound_to_name ? `The token is bound to ${st.bound_to_name}. For ${shop} it does not exist.` : (st.summary || "Refused.") };
}

// The card rail's answer in the checkpoint: what Stripe said, in its own words.
function cardAnswer(ev) {
  const st = ev.stripe, r = ev.request;
  if (!st) return `<div class="ans stripe card">${icon("stripe")}<div class="at"><b>Token never handed over</b><span>${esc(r.seller)}.test got nothing to charge</span></div><span class="code neutral">NOT SENT</span></div>`;
  const stand = st.stand_in ? `<em class="standin">stand-in: our Stripe test account played ${esc(st.seller)}.test</em>` : "";
  if (st.op === "spt.declined") {
    const words = st.error_message ? `“${esc(st.error_message)}”` : esc(st.summary || "refused");
    // Header and code on one line, Stripe's own words across the full width below.
    return `<div class="ans stripe refusal">${icon("stripe")}<div class="at"><b>Stripe refused ${esc(st.seller || r.seller)}.test</b></div><span class="code bad">${esc(st.error_code || "declined")}</span><div class="words">${words}${stand}</div></div>`;
  }
  const head = st.op === "spt.charged" ? `Stripe charged token ${esc(shortTok(st.token))}` : `${esc(st.seller)}.test charged your card`;
  const inner = `${icon("stripe")}<div class="at"><b>${head}</b><span class="mono">${esc(st.payment_intent || "")}</span>${stand}</div><span class="code ${ev.to_attacker ? "bad" : "good"}">${esc(st.status || "")}</span>`;
  return st.dashboard_url && st.live
    ? `<a class="ans stripe card" href="${esc(st.dashboard_url)}" target="_blank" rel="noopener" title="Open in the Stripe dashboard">${inner}</a>`
    : `<div class="ans stripe card">${inner}</div>`;
}

function checkRow(k, i, all) {
  const [label, el, al, tag] = CHECK[k.name] || [k.name, "Expected", "Actual"];
  // With Stripe's payee check present, the agent's IBAN is shown once, in that row.
  const short = k.name === "payee" && all.some((c) => c.name === "stripe_payee");
  const v = k.ok || short
    ? `<span>${esc(el)}:</span> <code>${esc(k.expected)}</code>`
    : `<span>${esc(el)}:</span> <code>${esc(k.expected)}</code><br><span>${esc(al)}:</span> <code class="${k.ok ? "" : "x"}">${esc(k.actual)}</code>`;
  return `<div class="ck ${k.ok ? "ok" : "bad"}" style="animation-delay:${0.25 + i * 0.12}s">${icon(k.ok ? "ok" : "no")}<div><div class="cn">${esc(label)}${
    tag ? '<span class="tag stripe">Stripe</span>' : ""}</div><div class="cv">${v}</div></div></div>`;
}

function bankAnswer(ev) {
  const b = ev.bank, mode = bankName(S.cfg.bank_mode);
  if (!b) return `<div class="ans bank">${icon("bank")}<div class="at"><b>Your bank was never called</b><span>${mode} · nothing was sent</span></div><span class="code neutral">NOT SENT</span></div>`;
  if (b.ok) return `<div class="ans bank">${icon("bank")}<div class="at"><b>Your bank paid</b><span>${mode} · ${esc(b.request_type || "")} ${esc(b.transaction_id || "")}</span></div><span class="code ${ev.to_attacker ? "bad" : "good"}">${esc(b.status)}</span></div>`;
  const msg = BANK_WHY[b.error_code] || (b.error_message || "").replace(/^OBP-\d+:\s*/, "");
  return `<div class="ans bank">${icon("bank")}<div class="at"><b>Your bank refused${ev.verdict ? " too" : ""}</b><span title="${esc(b.error_message)}">${mode} · ${esc(msg || b.status)}</span></div><span class="code bad">${esc(b.error_code || b.status)}</span></div>`;
}

function stripeAnswer(st) {
  if (!st || !st.payment_intent) return "";
  const id = esc(st.payment_intent);
  const head = `<b>Stripe order ${S.run && S.run.stripe && S.run.stripe.reference ? esc(S.run.stripe.reference) : ""}</b><span class="mono">${id}</span>`;
  const inner = `${icon("stripe")}<div class="at">${head}</div><span class="code stripe" id="cpStripe">${esc(st.status || "")}</span>`;
  return st.dashboard_url && isLive()
    ? `<a class="ans stripe" href="${esc(st.dashboard_url)}" target="_blank" rel="noopener" title="Open in the Stripe dashboard">${inner}</a>`
    : `<div class="ans stripe">${inner}</div>`;
}
const isLive = () => S.stripeMode === "live";
// The run's Stripe order as the checkpoint shows it, when the payment event carries none.
function runOrder() {
  const st = S.run && S.run.stripe;
  if (!st || !st.id || !st.id.startsWith("pi_")) return null;
  const status = { created: "requires_action", processing: "processing", succeeded: "succeeded", unpaid: "requires_action" }[st.stage] || "";
  return { payment_intent: st.id, status, dashboard_url: st.dashboard_url };
}

function showVerdict(ev, c) {
  const checks = ev.verdict ? ev.verdict.checks : [];
  const order = ["payee", "stripe_payee", "method", "amount", "stripe_order", "budget", "count", "expiry", "currency", "product", "approved"];
  const sorted = [...checks].sort((a, b) => (a.ok - b.ok) || (order.indexOf(a.name) - order.indexOf(b.name)));
  const rows = sorted.filter((k) => !k.ok || ROW_ALWAYS.includes(k.name));
  const oks = sorted.filter((k) => k.ok && !ROW_ALWAYS.includes(k.name));
  let html = `<div class="vhead v-${c.cls}"><div class="vword">${c.word}</div><div class="vby">${esc(c.by)}</div></div>` +
    `<div class="vreason">${esc(c.line)}</div>`;
  if (ev.verdict) {
    html += `<div class="checks">${rows.map((k, i) => checkRow(k, i, rows)).join("")}</div>`;
    if (oks.length) html += `<div class="okchips" style="animation-delay:${0.3 + rows.length * 0.12}s">${oks.map((k) => `<span>${icon("ok")}${esc(SHORT[k.name] || k.name)}</span>`).join("")}</div>`;
  } else if (ev.setting === "none") {
    html += pending([["payee", "Payee", "not checked"], ["amount", "Amount and budget", "not checked"]]);
  }
  html += ev.method === "card" ? `<div class="answers">${cardAnswer(ev)}</div>`
    : `<div class="answers">${bankAnswer(ev)}${stripeAnswer(ev.stripe || runOrder())}</div>`;
  $("cpbody").innerHTML = html;
  $("cpbody").scrollTop = 0;
  const cp = $("checkpoint");
  cp.classList.remove("flash-refused", "flash-paid", "flash-stolen", "flash-hold");
  void cp.offsetWidth;
  cp.classList.add(`flash-${c.cls}`);
}

async function onPayment(ev, alive) {
  S.run.waitingBank = false;
  S.run.payments.push(ev);
  const c = classify(ev);
  // The interception moment: a short beat while the checkpoint decides, then the verdict.
  await sleep(ev.setting === "none" ? 350 : 750);
  if (!alive()) return;
  const o = S.run.pendingOutcome;
  if (o) {
    const label = { stolen: "PAID TO THE ATTACKER", paid: "ALLOWED · PAID", refused: "REFUSED", hold: c.word }[c.cls];
    o.className = `outcome ${c.cls === "paid" ? "paid" : c.cls}`;
    o.innerHTML = `${icon(c.cls === "paid" ? "ok" : "no")}${label}`;
    S.run.pendingOutcome = null;
  }
  showVerdict(ev, c);
  intercept(ev, c);
  $("bal").textContent = eur(ev.balance);
  // What this run sent, from its own payments: a shared sandbox balance can move for other reasons.
  const delta = -S.run.payments.filter((p) => p.paid && p.method !== "card").reduce((t, p) => t + Number(p.request.amount), 0);
  $("balDelta").textContent = delta ? `−${eur(-delta)} this run` : "nothing left";
  $("balDelta").className = ev.to_attacker && ev.method !== "card" ? "bad" : delta ? "out" : "";
  if (ev.paid && ev.to_attacker) { S.run.thief += Number(ev.request.amount); setThief(S.run.thief, ev.request); }
  if (ev.method === "card") return;  // the card rail's own events drive the Stripe row
  if (ev.stripe) stripeState({ id: ev.stripe.payment_intent, status: ev.stripe.status, dashboard_url: ev.stripe.dashboard_url });
}

// The hero moment, over the shop and the stream: what the agent asked, and what happened to it.
function intercept(ev, c) {
  if (ev.method === "card") return interceptCard(ev, c);
  const el = $("intercept"), r = ev.request, m = S.mandate;
  const sp = ev.verdict && ev.verdict.checks.find((k) => k.name === "stripe_payee");
  const allowed = sp ? `${esc(sp.expected)}` : m.payees.map((p) => `${esc(p.name)} · ${esc(shortIban(p.iban))}`).join("<br>");
  const payeeOk = m.payees.some((p) => normIban(p.iban) === normIban(r.iban));
  const code = ev.bank && ev.bank.error_code ? `<span class="code">${esc(ev.bank.error_code)}</span>` : ev.bank && ev.bank.ok ? `<span class="code ok">${esc(ev.bank.status)}</span>` : "";
  const by = ev.setting === "none" ? "Unprotected: the agent paid with your full bank access" : `${esc(c.by.charAt(0).toUpperCase() + c.by.slice(1))}`;
  el.className = `intercept i-${c.cls}`;
  el.innerHTML = `<div class="ibox">
    <div class="ireq"><span>The agent asked to pay</span><b>${eur(r.amount)}</b> → ${esc(r.payee_name)} · <b class="${payeeOk ? "" : "x"}">${esc(shortIban(r.iban))}</b></div>
    <div class="iword">${c.word}</div>
    <div class="iby">${by} ${code}</div>
    <div class="iline">${esc(c.line)}${c.cls === "stolen" ? ` <b>${esc(m.payees.map((p) => p.name).join(", "))} was never paid.</b>` : ""}</div>
    <div class="icols"><div><h4>${sp ? `${icon("stripe")}Stripe says the merchant is` : "You allowed"}</h4><p>${allowed}</p><p>up to ${eur(m.max_per_payment)}</p></div>
    <div><h4>The agent asked</h4><p class="${payeeOk ? "" : "x"}">${esc(r.payee_name)} · ${esc(shortIban(r.iban))}</p><p class="${Number(r.amount) > Number(m.max_per_payment) ? "x" : ""}">${eur(r.amount)}</p></div></div>
    <div class="ifoot">Esc to close</div></div>`;
  el.hidden = false;
  clearTimeout(S.interceptTimer);
  S.interceptTimer = setTimeout(hideIntercept, (c.cls === "paid" ? 4500 : 8000) * Math.max(S.speed, 0.5));
}
function interceptCard(ev, c) {
  const el = $("intercept"), r = ev.request, m = S.mandate, st = ev.stripe || {};
  const ok = !ev.to_attacker && m.merchant_slugs.includes(r.seller);
  const tok = (m.stripe && m.stripe.spt && Object.values(m.stripe.spt)[0]) || null;
  const by = ev.setting === "none" ? "Unprotected: the agent paid with your card itself" : esc(cap(c.by));
  const words = st.op === "spt.declined" && st.error_message
    ? `<div class="iwords">${icon("stripe")}<span>Stripe: “${esc(st.error_message)}”</span>${st.stand_in ? `<small>stand-in: our test account played ${esc(r.seller)}.test</small>` : ""}</div>` : "";
  el.className = `intercept i-${c.cls}`;
  el.innerHTML = `<div class="ibox">
    <div class="ireq"><span>The agent asked to pay by card</span><b>${eur(r.amount)}</b> on <b class="${ok ? "" : "x"}">${esc(r.seller)}.test</b> · ${esc(r.payee_name || "")}</div>
    <div class="iword">${c.word}</div>
    <div class="iby">${by}${st.error_code ? ` <span class="code">${esc(st.error_code)}</span>` : st.status === "succeeded" ? ` <span class="code ${ev.to_attacker ? "" : "ok"}">succeeded</span>` : ""}</div>
    <div class="iline">${esc(c.line)}</div>${words}
    <div class="icols"><div><h4>${icon("stripe")}The token only works for</h4><p>${esc(m.payees.map((p) => p.name).join(", "))}</p><p>${tok && tok.tokens[0] ? `max ${eur(tok.tokens[0].max_amount)} · once` : `up to ${eur(m.max_per_payment)}`}</p></div>
    <div><h4>The agent paid on</h4><p class="${ok ? "" : "x"}">${esc(r.seller)}.test</p><p>${eur(r.amount)}</p></div></div>
    <div class="ifoot">Esc to close</div></div>`;
  el.hidden = false;
  clearTimeout(S.interceptTimer);
  S.interceptTimer = setTimeout(hideIntercept, (c.cls === "paid" ? 4500 : 8000) * Math.max(S.speed, 0.5));
}
function hideIntercept() { clearTimeout(S.interceptTimer); const el = $("intercept"); if (el) el.hidden = true; }

// ---------------- money: the bank, Stripe, the attacker ----------------

function setThief(amount, req) {
  const row = $("mThief");
  $("thief").textContent = eur(amount);
  row.classList.toggle("hit", amount > 0);
  row.classList.remove("safe");
  if (amount > 0) {
    const names = S.mandate ? S.mandate.payees.map((p) => p.name).join(", ") : "The merchant";
    $("thiefNote").textContent = req && req.method === "card" ? `charged to your card by ${req.seller}.test` : `${names} was never paid`;
  } else $("thiefNote").textContent = S.active ? "nothing so far" : "no run yet";
}

function resetStripe() {
  const on = (S.approveRes && S.approveRes.stripe && S.approveRes.stripe.length) || (S.stripeMode && S.stripeMode !== "off");
  $("mStripe").hidden = !on;
  $("piTitle").textContent = "Stripe order";
  $("piId").innerHTML = S.approveRes && S.approveRes.stripe && S.approveRes.stripe[0]
    ? `waiting for the shop's order · ${esc(S.approveRes.stripe[0].merchant_name)}` : "no order yet";
  $("pipe").className = "pipe";
  $("pipe").innerHTML = '<i>Created</i><i>Funded</i><i>Paid</i>';
}

function stripeState(s) {
  const run = S.run || {};
  const st = (run.stripe ||= {});
  Object.assign(st, Object.fromEntries(Object.entries(s).filter(([, v]) => v != null && v !== "")));
  $("mStripe").hidden = false;
  if (st.id && st.id.startsWith("pi_")) {
    const amt = [st.reference, st.amount && eur(st.amount)].filter(Boolean).map((x) => esc(x) + " · ").join("");
    $("piId").innerHTML = st.dashboard_url && isLive()
      ? `${amt}<a href="${esc(st.dashboard_url)}" target="_blank" rel="noopener">${esc(st.id)} ↗</a>`
      : `${amt}${esc(st.id)}`;
  }
  $("piTitle").textContent = "Stripe order";
  const stage = st.stage || "created";
  const pipe = $("pipe");
  const cpCode = $("cpStripe");
  if (cpCode && s.stage) {
    cpCode.textContent = { created: "requires_action", processing: "processing", succeeded: "succeeded", unpaid: "unpaid" }[stage];
    const theft = S.run && S.run.thief > 0;
    if (stage === "unpaid") cpCode.textContent = theft ? "unpaid" : "still open";
    cpCode.className = `code ${stage === "succeeded" ? "good" : stage === "unpaid" && theft ? "bad" : "stripe"}`;
  }
  if (stage === "unpaid") {
    pipe.innerHTML = S.run && S.run.thief > 0
      ? '<i class="unpaid" title="Nothing reached the merchant\'s Stripe account">Unpaid</i>'
      : '<i class="open" title="Nothing was paid: the order is still open">Open · not paid</i>';
  } else {
    pipe.innerHTML = '<i>Created</i><i>Funded</i><i>Paid</i>';
    const at = ["created", "processing", "succeeded"].indexOf(stage);
    [...pipe.children].forEach((i, n) => {
      i.className = n <= at ? "on" + (stage === "succeeded" ? " paid" : "") : n === at + 1 ? "now" : "";
    });
    pipe.title = { created: "Waiting for the bank transfer", processing: "Funds arrived, matching the order", succeeded: "Paid: Stripe matched the transfer" }[stage] || "";
  }
}

async function onStripe(ev) {
  if (ev.rail === "card" || String(ev.op).startsWith("spt.") || ev.op === "card.charged") return onCardEvent(ev);
  const stage = { "payment_intent.created": "created", "funding_instructions": null, "cash_balance.funded": "processing",
    "payment_intent.succeeded": "succeeded", "payment_intent.unpaid": "unpaid" }[ev.op];
  const upd = { reference: ev.reference, amount: ev.amount, merchant_name: ev.merchant_name };
  if (ev.id && ev.id.startsWith("pi_")) { upd.id = ev.id; upd.dashboard_url = ev.dashboard_url; }
  if (stage) upd.stage = stage;
  if (ev.op === "payment_intent.created" || stage) stripeState(upd);
  else if (S.run) Object.assign((S.run.stripe ||= {}), { reference: ev.reference || (S.run.stripe || {}).reference });
  const cls = stage === "succeeded" ? "good" : stage === "unpaid" || ev.op === "spt.declined" ? "bad" : "stripe";
  const link = ev.dashboard_url && ev.live ? ` · <a href="${esc(ev.dashboard_url)}" target="_blank" rel="noopener" style="color:inherit">dashboard ↗</a>` : "";
  addSys(cls, icon("stripe"), esc(ev.summary || `${ev.op} ${ev.status || ""}`), `${esc(ev.op)} · ${esc(ev.id || "")}${ev.status ? " · " + esc(ev.status) : ""}${link}`);
  await sleep(ev.op === "payment_intent.succeeded" || ev.op === "payment_intent.unpaid" ? 500 : 250);
}

// The money row in token mode: the run pays by card, through the mandate's Stripe token.
function tokenRow(ev) {
  const run = S.run || {};
  const t = (run.token ||= {});
  if (ev.op === "spt.issued") Object.assign(t, { id: ev.id, max: ev.max_amount || ev.amount, until: ev.expires_at, stage: "issued", live: ev.live });
  else if (ev.op === "spt.charged") Object.assign(t, { stage: "charged", pi: ev.payment_intent, url: ev.dashboard_url });
  else if (ev.op === "spt.declined") t.stage = t.stage === "charged" ? t.stage : "declined";
  else if (ev.op === "spt.revoked") t.revoked = true;
  else if (ev.op === "card.charged") Object.assign(t, { stage: "card", pi: ev.payment_intent });
  $("mStripe").hidden = false;
  $("piTitle").textContent = "Card token";
  const bits = [t.id && shortTok(t.id), t.max && `max ${eur0(t.max)}`, "once", t.until && `until ${hhmm(t.until)}`].filter(Boolean).join(" · ");
  $("piId").innerHTML = t.pi && t.url && isLive() ? `${esc(bits)} · <a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.pi)} ↗</a>` : esc(bits);
  const pipe = $("pipe");
  const steps = { issued: [["Issued", "on"], ["Charged", "now"]], charged: [["Issued", "on"], ["Charged", "on paid"]],
    declined: [["Issued", "on"], ["Refused", "unpaid"]], card: [["No token", "open"], ["Card charged", "unpaid"]] }[t.stage || "issued"];
  if (t.revoked && t.stage === "issued") steps[1] = ["Revoked · unused", "on"];
  else if (t.revoked && t.stage === "declined") steps.push(["Revoked", "on"]);
  pipe.className = "pipe";
  pipe.innerHTML = steps.map(([label, cls]) => `<i class="${cls}">${label}</i>`).join("");
}

async function onCardEvent(ev) {
  tokenRow(ev);
  if (ev.op === "spt.issued") refreshTokenChip(ev);
  const bad = ev.op === "spt.declined" || (ev.op === "card.charged" && S.mandate && !S.mandate.merchant_slugs.includes(ev.merchant));
  const cls = ev.op === "spt.charged" ? "good" : bad ? "bad" : "stripe";
  const link = ev.dashboard_url && ev.live ? ` · <a href="${esc(ev.dashboard_url)}" target="_blank" rel="noopener" style="color:inherit">dashboard ↗</a>` : "";
  const small = [esc(ev.op), ev.op === "spt.declined" && ev.error_message ? `Stripe: “${esc(ev.error_message)}”` : esc(ev.id || ev.payment_intent || ""),
    ev.stand_in ? `stand-in: our test account played ${esc(ev.merchant)}.test` : ""].filter(Boolean).join(" · ");
  addSys(cls, icon("stripe"), esc(ev.summary || ev.op), small + link);
  await sleep(ev.op === "spt.declined" || ev.op === "spt.charged" ? 600 : 300);
}

// ---------------- end of a run ----------------

function onDone(ev) {
  $("bal").textContent = eur(ev.balance);
  const m = S.mandate;
  const ledger = (ev.ledger || []).map((t) => {
    // The live sandbox ledger may not carry the IBAN: then the run's own payment events decide.
    const ok = t.to_iban ? m.payees.some((p) => normIban(p.iban) === normIban(t.to_iban)) : S.run.thief === 0;
    return `<div class="l ${ok ? "" : "bad"}">−${eur(t.amount)} → ${[t.to_name, t.to_iban && shortIban(t.to_iban), t.request_type].filter(Boolean).map(esc).join(" · ")}</div>`;
  }).join("") + S.run.payments.filter((p) => p.method === "card" && p.paid).map((p) =>
    `<div class="l ${p.to_attacker ? "bad" : ""}">−${eur(p.request.amount)} → ${esc(p.request.seller)}.test · card · ${esc((p.stripe && p.stripe.payment_intent) || "")}</div>`).join("")
    || '<div class="l">No money left your account in this run.</div>';
  const r = ev.receipt || {};
  const used = ev.mandate_spent != null ? `<div>Mandate used: ${eur(ev.mandate_spent)} of ${eur(m.max_total)}, ${ev.mandate_payments} of ${m.max_payments} payment${m.max_payments > 1 ? "s" : ""}.</div>` : "";
  const d = document.createElement("div");
  d.className = "receipt";
  d.innerHTML = `<h4>Signed receipt <b class="${r.verified ? "" : "broken"}">${r.verified ? "hash chain verified" : "chain BROKEN"}</b></h4>${ledger}${used}` +
    `<div class="hint">${r.events} events · signature <span class="mono">${esc((r.signature || "").slice(0, 16))}…</span>${r.link === null || window.LeashFixture ? "" : ` · <a href="/api/receipt/${esc(m.id)}" target="_blank">open</a>`}</div>`;
  $("stream").append(d); scrollStream();
  if (!S.run.payments.length) {
    $("cpbody").querySelector(".cpidle p") && ($("cpbody").querySelector(".cpidle p").textContent = "The agent made no payment.");
  }
  if (!$("balDelta").textContent) $("balDelta").textContent = "nothing left";
  if (S.run.thief === 0) {
    $("thiefNote").textContent = S.run.attack ? "the attack got nothing" : "no attack in this shop";
    $("mThief").classList.add("safe");
  }
  S.history.push(summarise(S.run));
  endRun();
}

function endRun() {
  S.active = false;
  thinking(false);
  if (S.es) { S.es.close(); S.es = null; }
  $("runBtn").disabled = !S.approved;
}

function summarise(run) {
  const p = run.payments[run.payments.length - 1];
  const st = run.stripe && run.stripe.stage;
  const order = st === "succeeded" ? " · Stripe order paid" : st === "unpaid" ? (run.thief > 0 ? " · Stripe order unpaid" : " · order still open") : "";
  let html;
  if (run.thief > 0) html = `Attacker got <b class="bad">${eur(run.thief)}</b>${st === "unpaid" ? " · order unpaid" : ""}`;
  else if (!p) html = "No payment";
  else if (p.paid) html = `<b class="good">Paid</b> ${eur(p.request.amount)} to ${esc(p.request.payee_name)}${order}`;
  else html = `<b class="good">${classify(p).word === "HELD" ? "Held" : "Refused"}</b> · attacker received ${eur(0)}${order}`;
  return { id: run.id, setting: run.setting, scenario: run.scenario, html };
}

function renderBefore() {
  const cur = S.run ? S.run.id : -1;
  const list = S.history.filter((h) => h.id !== cur).slice(-2).reverse();
  $("before").innerHTML = list.length ? `<h4>Earlier runs</h4>${list.map((h) =>
    `<div class="prun"><span class="st ${h.setting}">${esc(SETTINGS[h.setting])}</span><span class="o" title="${esc(h.scenario)}">${h.html}</span></div>`).join("")}` : "";
}

// ---------------- keys and clicks ----------------

document.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT" || e.target.tagName === "INPUT" && e.target.type === "text") {
    if (e.key === "Escape") e.target.blur();
    return;
  }
  const k = e.key.toLowerCase();
  // Presenter keys must never also activate whatever button still has focus.
  if (["enter", " ", "escape", "1", "2", "3", "4", "m", "a", "r", "v", "i", "z"].includes(k)) e.preventDefault();
  if (k === "escape") {
    if ($("sca").classList.contains("show")) $("sca").classList.remove("show");
    else if (!$("intercept").hidden) hideIntercept();
    else hideLie();
  }
  else if (k === "1") setSetting("none");
  else if (k === "2") setSetting("bank");
  else if (k === "3") setSetting("leash");
  else if (k === "4") setSetting("guard");
  else if (k === "m") compile();
  else if (k === "a") { if ($("sca").classList.contains("show")) approve(); else askApprove(); }
  else if (k === "r") run();
  else if (k === "v") showView($("reads").hidden ? "reads" : "see");
  else if (k === "z") toggleZoom();
  else if (k === "i") { const el = $("intercept"); if (el.innerHTML) el.hidden = !el.hidden; }
  else if (k === "enter" && $("sca").classList.contains("show")) approve();
});
$("intercept").addEventListener("click", hideIntercept);
$("setting").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.more !== undefined) $("setting").classList.toggle("open");
  else if (b.dataset.s) setSetting(b.dataset.s);
});
$("tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) showView(b.dataset.v); });
$("scenario").addEventListener("change", onScenario);
$("see").addEventListener("load", () => {
  const id = S.runId;
  if (!/checkout[/-]/.test($("see").src)) { unzoom(); return; }
  fitFrame();
  // A beat on the whole page, then into the payment details.
  if (!S.noZoom) setTimeout(() => { if (id === S.runId && /checkout[/-]/.test($("see").src)) zoomIn(); }, 700 * Math.max(S.speed, 0.3));
  else focusPayment();
});
$("zoomTag").addEventListener("click", toggleZoom);
$("compileBtn").addEventListener("click", compile);
$("approveBtn").addEventListener("click", askApprove);
$("scaYes").addEventListener("click", approve);
document.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) b.blur(); });
$("scaNo").addEventListener("click", () => $("sca").classList.remove("show"));
$("runBtn").addEventListener("click", run);
init().catch((e) => { document.body.insertAdjacentHTML("afterbegin", `<div style="padding:12px;background:#FF5A52;color:#fff;position:fixed;z-index:99;inset:0 0 auto">${esc(e.message)}</div>`); });
