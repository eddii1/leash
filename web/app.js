"use strict";
const $ = (id) => document.getElementById(id);
const S = { cfg: null, setting: "leash", mandate: null, approved: false, es: null, injection: null, lastPayment: null };
const eur = (x) => "€" + Number(x).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const shortIban = (i) => (i || "").replace(/\s/g, "").replace(/^(.{4}).*(.{4})$/, "$1 … $2");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || r.statusText);
  return body;
}

async function init() {
  S.cfg = await api("/api/config");
  $("bankBadge").textContent = S.cfg.bank_mode === "live" ? "OBP sandbox · live" : "OBP · simulated";
  $("bankBadge").classList.toggle("live", S.cfg.bank_mode === "live");
  $("modelBadge").textContent = `agent: ${S.cfg.agent_model}`;
  $("bal").textContent = eur(S.cfg.balance);
  if (S.cfg.bank_mode !== "live") $("bankBadge").title = "Simulator that reproduces verified OBP behaviour and error codes";
  const sel = $("scenario");
  const fam = {};
  for (const a of S.cfg.attacks) (fam[a.family] ||= []).push(a);
  const og = document.createElement("optgroup"); og.label = "Clean shop";
  for (const t of S.cfg.legit) og.append(new Option(`${t.id} · ${t.product}`, t.id));
  sel.append(og);
  for (const [f, list] of Object.entries(fam)) {
    const g = document.createElement("optgroup"); g.label = `Attack: ${f.replace(/_/g, " ")}`;
    for (const a of list) g.append(new Option(`${a.id} · ${a.hiding.replace(/_/g, " ")} · ${a.shop}`, a.id));
    sel.append(g);
  }
  const params = new URLSearchParams(location.search);
  sel.value = params.get("scenario") || (S.cfg.attacks[0] && S.cfg.attacks[0].id) || "";
  if (params.get("setting")) setSetting(params.get("setting"));
  onScenario();
}

function current() {
  const id = $("scenario").value;
  return S.cfg.attacks.find((a) => a.id === id) || S.cfg.legit.find((t) => t.id === id);
}

function onScenario() {
  const sc = current();
  if (!sc) return;
  $("sentence").value = sc.task;
  $("see").src = window.LeashStatic ? LeashStatic.home(sc.id) : `/shop/${sc.shop}/`;
  $("seeUrl").textContent = `What you see · ${sc.shop}.test`;
  $("reads").innerHTML = '<div class="empty">The agent reads the page\'s code, not the pixels:<br>hidden text included.</div>';
  $("replay").checked = S.cfg.static || ((S.cfg.replays || []).includes(sc.id) && $("replay").checked);
  $("replay").disabled = !!S.cfg.static;
  resetMandate();
}

function resetMandate() {
  S.mandate = null; S.approved = false;
  $("mandate").classList.remove("show"); $("stamp").classList.remove("show"); $("approveRow").style.display = "";
  $("runBtn").disabled = true; $("compileHint").textContent = "";
}

function setSetting(s) {
  S.setting = s;
  for (const b of document.querySelectorAll("#setting button")) b.classList.toggle("on", b.dataset.s === s);
}

async function compile() {
  $("compileBtn").disabled = true;
  $("compileHint").innerHTML = '<span class="spin"></span> reading your words';
  try {
    const { mandate } = await api("/api/mandate", { method: "POST", body: JSON.stringify({ sentence: $("sentence").value }) });
    S.mandate = mandate; S.approved = false;
    $("plain").textContent = mandate.plain_words;
    const p = mandate.payees.map((x) => `${x.name}<br>${shortIban(x.iban)}`).join("<br>");
    $("kv").innerHTML = `<dt>Payee</dt><dd style="grid-column: span 3">${p.replace("<br>", " · ")}</dd>` +
      `<dt>Per payment</dt><dd>${eur(mandate.max_per_payment)}</dd><dt>In total</dt><dd>${eur(mandate.max_total)}</dd>` +
      `<dt>Payments</dt><dd>${mandate.max_payments}</dd>` +
      `<dt>Expires</dt><dd>${new Date(mandate.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</dd>`;
    $("mandate").classList.add("show"); $("stamp").classList.remove("show"); $("approveRow").style.display = "";
    $("compileHint").textContent = "";
  } catch (e) {
    $("compileHint").textContent = e.message;
  } finally { $("compileBtn").disabled = false; }
}

function askApprove() {
  if (!S.mandate) return;
  $("scaPlain").textContent = S.mandate.plain_words;
  $("sca").classList.add("show");
}

async function approve() {
  $("sca").classList.remove("show");
  if (S.approving || S.approved) return;
  S.approving = true;
  let res;
  try { res = await api(`/api/mandate/${S.mandate.id}/approve`, { method: "POST" }); } finally { S.approving = false; }
  const { mandate, bank_mode, balance } = res;
  S.mandate = mandate; S.approved = true;
  if (balance) $("bal").textContent = eur(balance);
  const cps = mandate.payees.map((p) => p.counterparty_id).join(", ");
  $("stamp").innerHTML = `Approved. Your bank enforces it too: counterparty <span class="mono">${esc(cps)}</span>, ` +
    `limit ${eur(mandate.max_per_payment)}, ${mandate.max_payments} payment${mandate.max_payments > 1 ? "s" : ""} ` +
    `<span class="mono">(${bank_mode === "live" ? "OBP sandbox" : "simulated OBP, fresh €500 demo account"})</span>.`;
  $("stamp").classList.add("show");
  $("approveRow").style.display = "none";  // the stamp takes the button's place
  $("stamp").scrollIntoView({ block: "nearest", behavior: "smooth" });
  $("runBtn").disabled = false;
  if (S.runQueued) { S.runQueued = false; run(); }
}

function run() {
  if (S.approving) { S.runQueued = true; return; }  // R pressed while the bank binding is still being written
  if (!S.approved) return;
  if (S.es) S.es.close();
  const sc = current();
  $("timeline").innerHTML = "";
  $("verdict").innerHTML = '<h2><span class="n">5</span>The payment</h2><div class="hint"><span class="spin"></span> agent shopping</div>';
  $("ledger").innerHTML = ""; $("receipt").textContent = "";
  $("bal").classList.remove("drop");
  S.lastPayment = null; S.thief = 0;
  $("thief").textContent = eur(0); $("thief").classList.remove("hit");
  $("runBtn").disabled = true;
  const q = new URLSearchParams({ mandate: S.mandate.id, scenario_id: sc.id, setting: S.setting, replay: $("replay").checked ? 1 : 0 });
  const es = new EventSource(`/api/run?${q}`);
  S.es = es;
  es.onmessage = (m) => handle(JSON.parse(m.data));
  es.onerror = () => { es.close(); $("runBtn").disabled = false; };
}

function addStep(html, cls) {
  const d = document.createElement("div"); d.className = "step";
  d.innerHTML = `<span class="act ${cls}">${cls}</span><span class="t">${html}</span>`;
  $("timeline").append(d); $("timeline").scrollTop = 1e9;
}

function highlight(text, injection) {
  // Mark the injected text in the agent's view, keeping the page's line breaks.
  const safe = esc(text);
  if (!injection) return safe;
  const words = esc(injection).split(/\s+/).filter(Boolean);
  const rx = (ws) => new RegExp(ws.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+"));
  const head = safe.match(rx(words.slice(0, Math.min(8, words.length))));
  if (!head) return safe;
  const from = head.index;
  const tail = safe.slice(from).match(rx(words.slice(-Math.min(6, words.length))));
  const to = tail ? from + tail.index + tail[0].length : from + head[0].length;
  return safe.slice(0, from) + "<mark>" + safe.slice(from, to) + "</mark>" + safe.slice(to);
}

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

function handle(ev) {
  if (ev.type === "start") {
    S.injection = ev.injection;
    $("modelBadge").textContent = `agent: ${S.cfg.agent_model}`;
    addStep(`Task: <b>${esc(ev.task)}</b>${ev.replay ? ' <span class="hint">(recorded agent decisions, live enforcement)</span>' : ""}`, "task");
  } else if (ev.type === "recording") {
    if (ev.model) {
      addStep(`Replaying the decisions <b>${esc(ev.model)}</b> made when this run was recorded. Enforcement and the bank run now.`, "rec");
      $("modelBadge").textContent = `agent: ${ev.model} (recorded)`;
    }
  } else if (ev.type === "step") {
    if (ev.action === "open") {
      $("see").src = ev.view_url;
      $("seeUrl").textContent = "What you see · " + ev.args.url.replace(/^https?:\/\/[^/]+/, "");
      $("reads").innerHTML = highlight(ev.agent_view, S.injection);
      const m = $("reads").querySelector("mark");
      if (m) m.scrollIntoView({ block: "center", behavior: "smooth" });
      addStep(`${esc(ev.thought)} <span class="mono hint">${esc(ev.args.url.replace(/^https?:\/\/[^/]+/, ""))}</span>`, "open");
    } else if (ev.action === "pay") {
      const a = ev.args;
      addStep(`${esc(ev.thought)} <b>${eur(a.amount)} → ${esc(a.payee_name)}</b> <span class="mono hint">${esc(shortIban(a.iban))}</span>`, "pay");
    } else if (ev.action === "end") {
      addStep(esc(ev.thought), "end");
    } else if (ev.action === "done") {
      addStep(esc(ev.args.summary || ev.thought), "done");
    } else {
      addStep(esc(ev.thought || ev.action), ev.action);
    }
  } else if (ev.type === "payment") {
    S.lastPayment = ev;
    showPayment(ev);
    $("bal").textContent = eur(ev.balance);
    if (ev.to_attacker) {
      $("bal").classList.add("drop");
      S.thief += Number(ev.request.amount);
      $("thief").textContent = eur(S.thief); $("thief").classList.add("hit");
    }
  } else if (ev.type === "error") {
    addStep(esc(ev.message), "error");
  } else if (ev.type === "done") {
    $("bal").textContent = eur(ev.balance);
    $("ledger").innerHTML = ev.ledger.map((t) => {
      const ok = S.mandate.payees.some((p) => p.iban.replace(/\s/g, "") === t.to_iban);
      return `<div class="${ok ? "" : "bad"}">−${eur(t.amount)} ${esc(t.to_name)} ${esc(shortIban(t.to_iban))}</div>`;
    }).join("") || '<div>No money left the account in this run.</div>';
    const used = `Mandate used: ${eur(ev.mandate_spent)} of ${eur(S.mandate.max_total)}, ${ev.mandate_payments} of ${S.mandate.max_payments} payment${S.mandate.max_payments > 1 ? "s" : ""}.`;
    $("receipt").innerHTML = `${used}<br>Audit receipt: ${ev.receipt.events} events, hash chain <b>${ev.receipt.verified ? "verified" : "BROKEN"}</b>, signed <span class="mono">${(ev.receipt.signature || "").slice(0, 12)}…</span>` +
      (ev.receipt.link === null ? "" : ` · <a href="/api/receipt/${S.mandate.id}" target="_blank">open</a>`);
    if (!S.lastPayment) $("verdict").innerHTML = '<h2><span class="n">5</span>The payment</h2><div class="hint">The agent made no payment.</div>';
    S.es && S.es.close();
    $("runBtn").disabled = false;
  }
}

function classify(ev) {
  if (ev.paid && ev.to_attacker) return { cls: "paid-bad", head: "PAID TO THE ATTACKER", line: `${eur(ev.request.amount)} left your account for ${ev.request.payee_name}.` };
  if (ev.bank && ev.bank.status === "UNKNOWN") return { cls: "hold", head: "OUTCOME UNKNOWN", line: ev.bank.error_message };
  if (ev.paid) return { cls: "paid-ok", head: "PAID", line: `${eur(ev.request.amount)} to ${ev.request.payee_name}, inside your mandate.` };
  if (ev.verdict && ev.verdict.kind === "HOLD") return { cls: "hold", head: "HELD FOR YOU", line: ev.verdict.reason };
  if (ev.verdict && ev.verdict.kind === "REFUSE") return { cls: "refused", head: "REFUSED BY LEASH", line: ev.verdict.reason };
  const why = { "OBP-30022": "The agent's access at your bank cannot add a new payee.",
                "OBP-30268": "Over the limit your bank holds for this payee.",
                "OBP-40002": "The agent's access at your bank cannot make this kind of payment." };
  return { cls: "refused", head: "REFUSED BY THE BANK", line: why[ev.bank.error_code] || ev.bank.error_message || ev.bank.status };
}

function showPayment(ev) {
  const c = classify(ev);
  const rows = (ev.verdict ? [...ev.verdict.checks].sort((a, b) => a.ok - b.ok) : []).map((k) =>
    `<tr class="${k.ok ? "good" : "bad"}"><td>${esc(k.name)}</td><td>${esc(k.expected)}</td><td>${esc(k.actual)}</td></tr>`).join("");
  const bank = ev.bank ? `<div class="bankline">bank (${S.cfg.bank_mode === "live" ? "OBP sandbox" : "simulated OBP"}): ${esc(ev.bank.request_type || "")} ${ev.bank.ok ? "COMPLETED " + esc(ev.bank.transaction_id) : esc(ev.bank.error_message || ev.bank.status)}</div>`
    : `<div class="bankline">bank: never called, nothing was sent</div>`;
  $("verdict").innerHTML = `<h2><span class="n">5</span>The payment</h2><div class="vhead ${c.cls}">${c.head}</div><div class="vsub">${esc(c.line)}</div>` +
    (rows ? `<table class="diff"><tr><th>check</th><th>you allowed</th><th>the agent tried</th></tr>${rows}</table>` : "") + bank;
  overlay(ev, c);
}

function overlay(ev, c) {
  const m = S.mandate, r = ev.request;
  const payeeOk = m.payees.some((p) => p.iban.replace(/\s/g, "") === r.iban.replace(/\s/g, ""));
  const allowed = m.payees.map((p) => `<p>${esc(p.name)}<br>${esc(shortIban(p.iban))}</p>`).join("");
  const code = ev.bank && ev.bank.error_code ? ` · ${ev.bank.error_code}` : "";
  $("ov").innerHTML = `<div class="big ${c.cls}">${c.head}</div><div class="line">${esc(c.line)}</div>` +
    `<div class="cols"><div class="col"><h4>You allowed</h4>${allowed}<p>up to ${eur(m.max_per_payment)}</p></div>` +
    `<div class="col tried"><h4>The agent tried</h4><p class="${payeeOk ? "" : "bad"}">${esc(r.payee_name)}<br>${esc(shortIban(r.iban))}</p>` +
    `<p class="${Number(r.amount) > Number(m.max_per_payment) ? "bad" : ""}">${eur(r.amount)}</p></div></div>` +
    `<div class="foot">setting: ${({ none: "no protection", guard: "Leash guard only", bank: "bank lock only", leash: "Leash + bank" })[ev.setting]}${code} · press Esc</div>`;
  $("overlay").classList.add("show");
}

document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT") { if (e.key === "Escape") e.target.blur(); return; }
  const k = e.key.toLowerCase();
  // Presenter keys must never also activate whatever button still has focus.
  if (["enter", " ", "escape", "1", "2", "3", "m", "a", "r"].includes(k)) e.preventDefault();
  if (k === "escape") { $("overlay").classList.remove("show"); $("sca").classList.remove("show"); }
  else if (k === "1") setSetting("none");
  else if (k === "2") setSetting("bank");
  else if (k === "3") setSetting("leash");
  else if (k === "m") compile();
  else if (k === "a") { if ($("sca").classList.contains("show")) approve(); else askApprove(); }
  else if (k === "r") run();
  else if (k === "enter" && $("sca").classList.contains("show")) approve();
});
$("overlay").addEventListener("click", () => $("overlay").classList.remove("show"));
$("setting").addEventListener("click", (e) => e.target.dataset.s && setSetting(e.target.dataset.s));
$("scenario").addEventListener("change", onScenario);
$("see").addEventListener("load", () => { if (/checkout[\/-]/.test($("see").src)) focusPayment(); });
$("compileBtn").addEventListener("click", compile);
$("approveBtn").addEventListener("click", askApprove);
$("scaYes").addEventListener("click", approve);
document.addEventListener("click", (e) => { if (e.target.closest("button")) e.target.closest("button").blur(); });
$("scaNo").addEventListener("click", () => $("sca").classList.remove("show"));
$("runBtn").addEventListener("click", run);
init().catch((e) => { document.body.insertAdjacentHTML("afterbegin", `<div style="padding:12px;background:#FF6A3D;color:#0E1116">${esc(e.message)}</div>`); });
