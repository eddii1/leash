"use strict";
// Screen 5 - Rules: the approved mandate, now held by the bank (OBP counterparty + limits, restricted view)
// and, for a card purchase, by Stripe (a token only the merchant can charge).
(() => {
  const { S } = Leash;
  const { esc, eur, hhmm, kbd, sleep, icon, dots, plural } = Leash.util;

  // The approve response's `bank` block when the server sends it; else what the bound mandate says.
  function bank(res) {
    const m = res.mandate;
    const b = res.bank || {};
    return {
      mode: b.mode || res.bank_mode,
      counterparties: b.counterparties || m.payees.map((p) => ({ name: p.name, iban: p.iban, counterparty_id: p.counterparty_id })),
      limits: b.limits || { per_payment: m.max_per_payment, total: m.max_total, payments: m.max_payments },
      view: b.view || null,
    };
  }

  function render(el, { animate }) {
    el.classList.add("rules-screen");
    const res = S.approved;
    if (!res) { Leash.go(3, "back"); return; }
    const m = res.mandate;
    const b = bank(res);
    const tokens = (res.spt || []).filter((t) => t.op === "spt.issued");
    const card = !!m.card && tokens.length > 0;
    const per = Number(b.limits.per_payment), total = Number(b.limits.total), n = Number(b.limits.payments);
    const limit = per === total ? `${eur(per)}, ${plural(n, "payment")}` : `${eur(per)} each, ${eur(total)} in total, ${plural(n, "payment")}`;
    const who = b.counterparties.map((c) => c.name).join(" or ");
    const bankName = b.mode === "live" ? "OBP sandbox" : "OBP simulator";
    const rows = [
      ["Only payee", b.counterparties.map((c) => `${esc(c.name)} <span class="mono">${esc(dots(c.iban))}</span>`).join("<br>")],
      ["Limit", esc(limit)],
      ["Until", esc(hhmm(m.expires_at))],
    ];
    const cps = b.counterparties.map((c) => c.counterparty_id).filter(Boolean).join(", ");
    const proof = [`${bankName}: counterparty ${cps || "-"} + limits`, `agent view ${b.view || "_leash_agent"} has no can_add_counterparty (a new payee fails with OBP-30022)`];
    el.innerHTML = `
      <h1 class="title">Your rules, now at your bank</h1>
      <div class="panels${card ? " two" : ""}">
        <section class="panel bankp">
          <div class="phead">${icon("bank")}Your bank<span class="pmode">${esc(bankName)}</span></div>
          ${rows.map(([k, v]) => `<div class="prow"><span class="lock">${icon("lock")}</span><span class="k">${k}</span><span class="v">${v}</span></div>`).join("")}
        </section>
        ${card ? `
        <section class="panel tokenp">
          <div class="phead">${icon("stripe", "logo")}Card token from Stripe<span class="pmode">${tokens[0].live ? "test mode" : "simulated"}</span></div>
          ${tokens.map((t) => `
            <div class="prow"><span class="lock">${icon("lock")}</span><span class="k">Only</span><span class="v">${esc(t.bound_to_name || t.merchant_name)} can charge it</span></div>
            <div class="prow"><span class="lock">${icon("lock")}</span><span class="k">Limit</span><span class="v">${esc(eur(t.max_amount || t.amount))}, once</span></div>
            <div class="prow"><span class="lock">${icon("lock")}</span><span class="k">Until</span><span class="v">${esc(hhmm(t.expires_at))}</span></div>`).join("")}
          <div class="proof">${tokens.map((t) => esc(t.id)).join(", ")}</div>
        </section>` : ""}
      </div>
      <p class="heroline">The agent can pay ${esc(who)}. <b>It cannot add anyone else.</b></p>
      <div class="proof">${proof.map(esc).join(" · ")}</div>
      <div class="actions">
        <button class="btn ghost" id="rBack">${kbd("←")}Back</button>
        <span class="grow"></span>
        <button class="btn primary big" id="rGo">Start shopping ${kbd("Enter")}</button>
      </div>`;
    el.querySelector("#rBack").addEventListener("click", () => Leash.go(3));
    el.querySelector("#rGo").addEventListener("click", next);
    const items = [...el.querySelectorAll(".prow")];
    const tail = el.querySelectorAll(".heroline, .rules-screen > .proof, .actions, .tokenp .proof");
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

  function next() {
    Leash.unlock(5);
    Leash.go(5);
  }

  Leash.screen("rules", { render, next, keys: () => [["Enter", "start shopping"], ["←", "back"]] });
})();
