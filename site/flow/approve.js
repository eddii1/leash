"use strict";
// Screen 4 - Approve: one human sign-off on the shop and the limits.
// NEW needs one explicit confirmation of the shop; CHANGED is held: approve only through a two-step override.
(() => {
  const { S } = Leash;
  const { esc, eur, hhmm, kbd, sleep, icon, dots, plural } = Leash.util;

  const items = () => (S.verify && S.verify.merchants) || [];
  const tierOf = (it) => (it.your_history || {}).tier;
  const anyChanged = () => items().some((it) => tierOf(it) === "CHANGED");
  const anyNew = () => items().some((it) => it.needs_confirmation && tierOf(it) !== "CHANGED");
  const unresolved = () => !items().length || items().some((it) => !it.slug || !it.stripe);

  function ready() {
    if (S.approved) return true;
    if (unresolved()) return false;
    if (anyChanged() && !(S.override && S.overrideChecked)) return false;
    if (anyNew() && !S.confirmNew) return false;
    return true;
  }

  function lines() {
    const m = S.draft.mandate;
    const card = !!m.card;
    const who = items().map((it) => {
      const parts = [`<b>${esc(it.name)}</b>`];
      if (it.stripe && !card) parts.push(`<span class="mono">${esc(dots(it.stripe.iban))}</span>`);
      parts.push(it.stripe ? `<span class="st">${icon("stripe", "logo")}verified at Stripe</span>` : `<span class="alarm-text">not verified</span>`);
      return parts.join('<i class="dot">·</i>');
    }).join("<br>");
    const per = Number(m.max_per_payment), total = Number(m.max_total);
    const limit = [per !== total ? `Up to ${eur(per)} each, ${eur(total)} in total` : `Up to ${eur(per)}`,
      plural(m.max_payments, "payment"), `until ${hhmm(m.expires_at)}`];
    if (card) limit.push("by card only");
    return `<p class="l1">${who}</p><p class="l2">${limit.map(esc).join('<i class="dot">·</i>')}</p>`;
  }

  function gate() {
    if (S.approved) return "";
    if (unresolved()) {
      const it = items().find((x) => !x.slug || !x.stripe);
      return `<div class="gate alarm">${icon("no")}<div><b>This purchase cannot be approved.</b><span>${esc((it && it.hold_reason) || "The shop is not verified at Stripe.")}</span></div></div>`;
    }
    if (anyChanged()) {
      const it = items().find((x) => tierOf(x) === "CHANGED");
      const reason = (it.hold_reason || "").replace(" -> ", " → ");
      if (!S.override) {
        return `<div class="gate alarm">${icon("no")}<div><b>Held by Leash.</b><span>${esc(reason)}</span>
          <button class="link" id="aOverride">Approve anyway (override)</button></div></div>`;
      }
      return `<div class="gate alarm">${icon("no")}<div><b>Override.</b><span>${esc(reason)}</span>
        <label class="tick"><input type="checkbox" id="aOverrideOk"${S.overrideChecked ? " checked" : ""}><span>I checked the new account with the shop directly.</span></label></div></div>`;
    }
    if (anyNew()) {
      const it = items().find((x) => x.needs_confirmation);
      return `<div class="gate hold">${icon("warn")}<div><b>${esc(it.confirm_reason || `First time paying ${it.name}.`)}</b>
        <label class="tick"><input type="checkbox" id="aConfirm"${S.confirmNew ? " checked" : ""}><span>Yes, this is the ${esc(it.name)} I mean.</span></label></div></div>`;
    }
    return "";
  }

  function render(el) {
    el.classList.add("approve");
    if (!S.draft || !S.verify) { Leash.go(S.draft ? 2 : 0, "back"); return; }
    const done = S.approved;
    const overriding = anyChanged() && S.override;
    el.innerHTML = `
      <div class="apwrap">
        <h1 class="hero">Let your agent pay ${esc(S.draft.mandate.payees.map((p) => p.name).join(" or "))}?</h1>
        <div class="lines">${lines()}</div>
        ${gate()}
        <div class="apact">
          ${done
            ? `<span class="approved">${icon("ok")}Approved ${esc(hhmm(done.mandate.approved_at || new Date().toISOString()))}</span>
               <span class="grow"></span><button class="btn primary big" id="aNext">See the rules ${kbd("Enter")}</button>`
            : `<button class="btn ${overriding ? "danger" : "go"} big" id="aGo"${ready() ? "" : " disabled"}>${overriding ? "Approve anyway" : "Approve"} ${kbd("Enter")}</button>
               <button class="btn ghost big" id="aCancel">Cancel ${kbd("Esc")}</button>`}
        </div>
        <p class="sub" id="aSub">${done ? "Leash wrote these rules into your bank." : "At a real bank this is your usual strong authentication."}</p>
        <p class="err" id="aErr"></p>
      </div>`;
    const on = (id, ev, fn) => { const n = el.querySelector(id); if (n) n.addEventListener(ev, fn); };
    on("#aGo", "click", press);
    on("#aCancel", "click", () => Leash.go(0, "back"));
    on("#aNext", "click", () => Leash.go(4));
    on("#aOverride", "click", () => { S.override = true; Leash.refresh(); });
    on("#aOverrideOk", "change", (e) => { S.overrideChecked = e.target.checked; syncBtn(el); });
    on("#aConfirm", "change", (e) => { S.confirmNew = e.target.checked; syncBtn(el); });
  }

  function syncBtn(el) {
    const b = el.querySelector("#aGo");
    if (b) b.disabled = !ready();
  }

  async function press() {
    if (S.approved) { Leash.go(4); return; }
    const el = document.querySelector('.screen[data-step="approve"]:not(.out-fwd):not(.out-back) .inner');
    if (!ready()) {
      const g = el && el.querySelector(".gate");
      if (g) { g.classList.remove("nudge"); void g.offsetWidth; g.classList.add("nudge"); }
      return;
    }
    if (S.approving) return;
    S.approving = true;
    const b = el.querySelector("#aGo");
    b.disabled = true;
    b.innerHTML = `<span class="spin"></span>Writing your rules into your bank...`;
    el.querySelector("#aCancel").hidden = true;
    try {
      await Leash.approve();
    } catch (e) {
      S.approving = false;
      b.disabled = false;
      b.innerHTML = `Approve ${kbd("Enter")}`;
      el.querySelector("#aCancel").hidden = false;
      el.querySelector("#aErr").textContent = e.message;
      return;
    }
    S.approving = false;
    const act = el.querySelector(".apact");
    act.innerHTML = `<span class="approved pop">${icon("ok")}Approved ${esc(hhmm(S.approved.mandate.approved_at || new Date().toISOString()))}</span>`;
    el.querySelector(".gate")?.remove();
    await sleep(700);
    if (S.step === 3) Leash.go(4);
  }

  Leash.screen("approve", {
    render,
    next: press,
    onKey(e) {
      if (e.key === "Enter" && e.target && e.target.type === "checkbox") { press(); return true; }
      if (e.key === " " && !S.approved && !(e.target && e.target.matches && e.target.matches("input, button"))) {
        const box = document.querySelector("#aConfirm, #aOverrideOk");  // space ticks the confirmation
        if (box) { box.checked = !box.checked; box.dispatchEvent(new Event("change")); return true; }
      }
      return false;
    },
    keys: () => (S.approved ? [["Enter", "see the rules"], ["←", "back"]]
      : [["Enter", "approve"], ...(!unresolved() && ((anyNew() && !anyChanged()) || (anyChanged() && S.override)) ? [["Space", "tick the confirmation"]] : []), ["←", "back"]]),
  });
})();
