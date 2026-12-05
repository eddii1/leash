"use strict";
// Screen 4 - Rules: review and approve the mandate, then see it held by the bank (OBP counterparty + limits,
// restricted view) and, for a card purchase, by Stripe (a token only the merchant can charge).
// Left: rules in plain words and their sources. Right after approval: the OBP calls that wrote them, with key
// fields highlighted and linked to the rule they enforce.
(() => {
  const { S } = Leash;
  const { esc, eur, hhmm, kbd, sleep, icon, dots, plural, norm, ibanFull } = Leash.util;
  // The payee IBANs of this mandate: wherever one shows up in the OBP JSON, its value gets the same chip as the rule.
  let PAYEE_IBANS = new Set();

  // The approve response's `bank` block when the server sends it; else what the bound mandate says.
  function bank(res) {
    const m = res.mandate;
    const b = res.bank || {};
    return {
      mode: b.mode || res.bank_mode || S.cfg.bank_mode,
      counterparties: b.counterparties || m.payees.map((p) => ({ name: p.name, iban: p.iban, counterparty_id: p.counterparty_id })),
      limits: b.limits || { per_payment: m.max_per_payment, total: m.max_total, payments: m.max_payments },
      view: b.view || null,
      obp: Array.isArray(b.obp) ? b.obp : [],
      sources: b.sources || {},
      rules: Array.isArray(b.rules) ? b.rules : [],
    };
  }

  // Where a rule came from: the server's per-rule `source` when it sends one, else what screen 2 read.
  const RULE = { payee_name: "Payee name", payee_iban: "Payee IBAN", limit: "Max per payment", payments: "Number of payments", expires: "Valid until" };
  function source(b, key, fallback) {
    if (b.sources[key]) return b.sources[key];
    const r = b.rules.find((x) => x.key === key || x.rule === RULE[key] || x.rule === key);
    return (r && r.source) || fallback;
  }
  const isDefault = (how, k) => typeof how[k] === "string" && /\bdefault\b/i.test(how[k]);
  const itemsHaveStripe = () => ((S.verify && S.verify.merchants) || []).some((it) => it.stripe);
  function tag(text) {
    const t = String(text || "");
    const cls = /stripe/i.test(t) ? "stripe" : /default/i.test(t) ? "dflt" : /bank|obp/i.test(t) ? "bank" : "words";
    const short = t.replace(/^your bank's merchant directory$/i, "bank directory").replace(/^your bank \(OBP\)$/i, "your bank");
    return `<span class="srctag ${cls}" title="${esc(t)}">${esc(short)}</span>`;
  }

  // ---------- OBP JSON ----------
  // Fields a judge can match to a plain rule: group -> the rules row that enforces it.
  const HL = {
    counterparty_id: "payee", other_account_routing_address: "iban", other_account_secondary_routing_address: "iban",
    max_single_amount: "limit", max_total_amount: "limit", max_number_of_transactions: "count", can_add_counterparty: "nopayee",
  };
  const TITLES = [
    [/counterpart(y|ies)$|counterparty$|payee/i, "Create the payee (counterparty)", "Payee"],
    [/limit/i, "Set the limits", "Limits"],
    [/view|access/i, "The agent's restricted access (view)", "Agent access"],
  ];
  function titleOf(call, i) {
    const key = `${call.step || ""} ${call.path || ""}`;
    const hit = TITLES.find(([re]) => re.test(call.step || "")) || TITLES.find(([re]) => re.test(key.split("?")[0].split("/").slice(-1)[0] || ""));
    const said = call.title || (/\s/.test(call.step || "") ? call.step : "");
    return hit ? { long: said || hit[1], short: hit[2] } : { long: call.title || call.step || `Call ${i + 1}`, short: call.step || `Call ${i + 1}` };
  }
  const isPayeeIban = (v) => typeof v === "string" && v.length >= 15 && PAYEE_IBANS.has(norm(v));
  function scalar(v) {
    if (isPayeeIban(v)) return `<span class="js ibanval">"${esc(v)}"</span>`;
    if (typeof v === "string") return `<span class="js">"${esc(v)}"</span>`;
    if (typeof v === "number") return `<span class="jn">${v}</span>`;
    if (typeof v === "boolean") return `<span class="jb">${v}</span>`;
    return `<span class="jb">null</span>`;
  }
  function lines(v, ind, key, last, out) {
    const pad = "  ".repeat(ind);
    const pre = pad + (key != null ? `<span class="jk">"${esc(key)}"</span>: ` : "");
    const comma = last ? "" : ",";
    const g = key != null ? (HL[key] || (isPayeeIban(v) ? "iban" : null)) : null;
    if (v && typeof v === "object") {
      const arr = Array.isArray(v);
      const entries = arr ? v.map((x) => [null, x]) : Object.entries(v);
      if (!entries.length) { out.push({ h: `${pre}${arr ? "[]" : "{}"}${comma}`, g }); return; }
      out.push({ h: pre + (arr ? "[" : "{"), g });
      entries.forEach(([k, x], i) => lines(x, ind + 1, k, i === entries.length - 1, out));
      out.push({ h: pad + (arr ? "]" : "}") + comma });
    } else out.push({ h: pre + scalar(v) + comma, g });
  }
  function jsonHtml(v) {
    const out = [];
    lines(v, 0, null, true, out);
    return out.map((l) => `<span class="jl${l.g ? ` hl g-${l.g}` : ""}"${l.g ? ` data-g="${l.g}"` : ""}>${l.h}</span>`).join("");
  }
  function callHtml(call, i) {
    const t = titleOf(call, i);
    const st = call.status ? `<span class="ost${call.status >= 400 ? " bad" : ""}">${esc(call.status)}</span>` : "";
    const part = (name, body, open) => body == null ? "" :
      `<details${open ? " open" : ""}><summary>${name}</summary><pre class="json">${jsonHtml(body)}</pre></details>`;
    return `
      <div class="ocall" data-i="${i}"${i ? " hidden" : ""}>
        <div class="otitle">${esc(t.long)}</div>
        <div class="oline"><span class="meth m-${esc(String(call.method || "").toLowerCase())}">${esc(call.method || "")}</span><span class="opath">${esc(call.path || "")}</span>${st}</div>
        ${call.source ? `<div class="onote">${esc(call.source)}${call.mode ? ` · ${esc(call.mode)}` : ""}</div>` : ""}
        ${part("Request", call.request, true)}
        ${part("Response", call.response, true)}
      </div>`;
  }

  function render(el, { animate }) {
    el.classList.add("rules-screen");
    if (!S.draft || !S.verify) { Leash.go(S.draft ? 2 : 0, "back"); return; }
    const approved = !!S.approved;
    const res = S.approved || { mandate: S.draft.mandate };
    const m = res.mandate;
    const b = bank(res);
    PAYEE_IBANS = new Set(b.counterparties.map((c) => norm(c.iban)).filter(Boolean));
    const how = (S.draft && S.draft.extraction && S.draft.extraction.how) || {};
    const tokens = (res.spt || []).filter((t) => t.op === "spt.issued");
    const card = !!m.card && tokens.length > 0;
    const per = Number(b.limits.per_payment), total = Number(b.limits.total), n = Number(b.limits.payments);
    const limit = per === total ? eur(per) : `${eur(per)} each, ${eur(total)} in total`;
    const who = b.counterparties.map((c) => c.name).join(" or ");
    const bankName = b.mode === "live" ? "OBP sandbox" : "OBP simulator";
    const ibanFromStripe = (res.stripe || []).length > 0 || itemsHaveStripe();
    const rows = [
      { k: "Only payee", g: "payee iban",
        v: b.counterparties.map((c) => `<span class="pay"><span class="pname">${esc(c.name)}</span>${c.iban ? `<button class="ibanchip" type="button" title="Show it in what Leash sent your bank">${icon("stripe", "logo")}<span class="mono">${esc(ibanFull(c.iban))}</span></button>` : ""}</span>`).join(""),
        tags: [tag(source(b, "payee_name", "your words")), tag(source(b, "payee_iban", ibanFromStripe ? "Stripe" : "bank directory"))] },
      { k: "Limit", g: "limit", v: esc(limit), tags: [tag(source(b, "limit", "your words"))] },
      { k: "Payments", g: "count", v: esc(plural(n, "payment")),
        tags: [tag(source(b, "payments", isDefault(how, "payments") ? "Leash default" : "your words"))] },
      { k: "Until", g: "", v: esc(hhmm(m.expires_at)), tags: [tag(source(b, "expires", isDefault(how, "expiry") ? "Leash default" : "your words"))] },
      { k: "New payees", g: "nopayee", v: "Blocked for the agent", tags: [tag("your bank")] },
    ];
    const cps = b.counterparties.map((c) => c.counterparty_id).filter(Boolean).join(", ");
    const view = b.view || "_leash_agent";
    const obp = b.obp.length > 0;
    const tabs = b.obp.map((c, i) => `<button class="${i ? "" : "on"}" data-t="${i}"><span class="n">${i + 1}</span>${esc(titleOf(c, i).short)}</button>`).join("");
    el.innerHTML = `<div class="mid">
      <h1 class="title">${approved ? "Your rules, now at your bank" : "Review your rules. You approve them."}</h1>
      <div class="rgrid${obp ? " withobp" : ""}${card ? " withcard" : ""}">
        <div class="rleft">
          <section class="panel bankp">
            <div class="phead">${icon("bank")}${approved ? "Your bank enforces these" : "Your OBP mandate"}<span class="pmode">${esc(bankName)}</span></div>
            ${rows.map((r) => `<div class="prow" data-g="${r.g}"><span class="lock">${icon("lock")}</span><span class="k">${r.k}</span><span class="v">${r.v}</span><span class="tags">${r.tags.join("")}</span></div>`).join("")}
          </section>
          ${card ? `
          <section class="panel tokenp">
            <div class="phead">${icon("stripe", "logo")}Card token from Stripe<span class="pmode mono">${tokens.map((t) => esc(t.id)).join(", ")}${tokens[0].live ? "" : " (simulated)"}</span></div>
            ${tokens.map((t) => `<div class="prow tok"><span class="lock">${icon("lock")}</span><span class="v">Only ${esc(t.bound_to_name || t.merchant_name)} can charge it: ${esc(eur(t.max_amount || t.amount))}, once, until ${esc(hhmm(t.expires_at))}</span></div>`).join("")}
          </section>` : ""}
        </div>
        ${obp ? `
        <section class="obp"><div class="oin">
          <div class="ohead"><span>${icon("bank")}What Leash sent your bank</span><span class="pmode">${esc(bankName)} API</span></div>
          <div class="otabs">${tabs}</div>
          <div class="obody">${b.obp.map(callHtml).join("")}</div>
        </div></section>` : ""}
      </div>
      ${LeashApproval.gate()}
      <p class="heroline">${approved ? `The agent can pay ${esc(who)}. <b>It cannot add anyone else.</b>` : "Built from your words and verified at Stripe. <b>No shop page can rewrite it.</b>"}</p>
      <div class="proof bankproof"${obp ? " hidden" : ""}>${esc(approved ? `${bankName}: counterparty ${cps || "-"} + limits · agent view ${view} has no can_add_counterparty (a new payee fails with OBP-30022)` : "On approval: OBP counterparty + payment limits + restricted _leash_agent view. The agent cannot add a payee.")}</div></div>
      <div class="actions">
        <button class="btn ghost" id="rBack">${kbd("←")}Back</button>
        <span class="grow"></span>
        ${LeashApproval.actions()}
      </div>
      <p class="err" id="aErr"></p>`;
    LeashApproval.wire(el, { next, back: () => Leash.go(2) });
    if (obp) wireObp(el);
    const items = [...el.querySelectorAll(".prow")];
    const tail = el.querySelectorAll(".obp, .gate, .heroline, .bankproof, .actions, .tokenp .proof");
    if (!animate) { items.forEach((r) => r.classList.add("show", "shut")); tail.forEach((t) => t.classList.add("show")); return; }
    el.classList.add("anim");
    (async () => {
      await sleep(300);
      for (const r of items) {
        if (!r.isConnected) return;
        r.classList.add("show");
        setTimeout(() => r.classList.add("shut"), 220 * S.speed);
        await sleep(400);
      }
      tail.forEach((t) => t.classList.add("show"));
    })();
  }

  function wireObp(el) {
    const tab = (i) => {
      el.querySelectorAll(".otabs button").forEach((x) => x.classList.toggle("on", Number(x.dataset.t) === i));
      el.querySelectorAll(".ocall").forEach((c) => { c.hidden = Number(c.dataset.i) !== i; });
    };
    el.querySelectorAll(".otabs button").forEach((x) => x.addEventListener("click", () => tab(Number(x.dataset.t))));
    // A rule <-> the JSON fields that enforce it: hover lights them up, a click opens the call that holds them.
    const groups = (row) => (row.dataset.g || "").split(" ").filter(Boolean);
    el.querySelectorAll(".prow[data-g]").forEach((row) => {
      if (!groups(row).length) return;
      row.classList.add("linked");
      const hot = (on) => groups(row).forEach((g) => el.querySelectorAll(`.jl[data-g="${g}"]`).forEach((l) => l.classList.toggle("hot", on)));
      row.addEventListener("mouseenter", () => hot(true));
      row.addEventListener("mouseleave", () => hot(false));
      row.addEventListener("click", (e) => {
        if (e.target.closest(".ibanchip")) return;
        const call = el.querySelector(`.ocall .jl[data-g="${groups(row)[0]}"]`);
        if (!call) return;
        tab(Number(call.closest(".ocall").dataset.i));
        hot(true);
        call.scrollIntoView({ block: "nearest", behavior: "smooth" });
      });
    });
    // The IBAN chip <-> the IBAN values in the JSON: open the call that holds the first one and pulse them all.
    const pulse = () => {
      const first = el.querySelector(".ocall .ibanval");
      if (!first) return;
      tab(Number(first.closest(".ocall").dataset.i));
      const vals = el.querySelectorAll(".ocall:not([hidden]) .ibanval");
      vals.forEach((v) => { v.classList.remove("pulse"); void v.offsetWidth; v.classList.add("pulse"); });
      first.scrollIntoView({ block: "nearest", behavior: "smooth" });
    };
    el.querySelectorAll(".ibanchip").forEach((chip) => {
      chip.addEventListener("mouseenter", pulse);
      chip.addEventListener("focus", pulse);
      chip.addEventListener("click", (e) => { e.stopPropagation(); pulse(); });
    });
  }

  function next() {
    if (!S.approved) { LeashApproval.press(); return; }
    Leash.unlock(4);
    Leash.go(4);
  }

  Leash.screen("rules", { render, next, onKey: LeashApproval.onKey, keys: LeashApproval.keys });
})();
