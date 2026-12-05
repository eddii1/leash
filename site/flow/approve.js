"use strict";
// Approval controls embedded in Rules. The user reviews the exact mandate, approves it once, then the same
// screen reveals the OBP counterparty, limits and restricted agent view written by the approve response.
// NEW needs one explicit confirmation of the shop; CHANGED needs the two-step override.
window.LeashApproval = (() => {
  const { S } = Leash;
  const { esc, hhmm, kbd, icon } = Leash.util;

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
    return `<div class="gate approval-note">${icon("lock")}<div><b>Your approval writes these rules into OBP.</b><span>The agent cannot add a payee or exceed these limits.</span></div></div>`;
  }

  function actions() {
    if (S.approved) {
      return `<span class="approved">${icon("ok")}Approved ${esc(hhmm(S.approved.mandate.approved_at || new Date().toISOString()))}</span>
        <button class="btn primary" id="rGo">Start shopping ${kbd("Enter")}</button>`;
    }
    const overriding = anyChanged() && S.override;
    return `<button class="btn ${overriding ? "danger" : "go"}" id="aGo"${ready() ? "" : " disabled"}>${overriding ? "Approve anyway" : "Approve these rules"} ${kbd("Enter")}</button>`;
  }

  function wire(el, { next, back }) {
    const on = (id, ev, fn) => { const n = el.querySelector(id); if (n) n.addEventListener(ev, fn); };
    on("#aGo", "click", press);
    on("#rBack", "click", back);
    on("#rGo", "click", next);
    on("#aOverride", "click", () => { S.override = true; Leash.refresh(); });
    on("#aOverrideOk", "change", (e) => { S.overrideChecked = e.target.checked; syncButton(el); });
    on("#aConfirm", "change", (e) => { S.confirmNew = e.target.checked; syncButton(el); });
  }

  function syncButton(el) {
    const button = el.querySelector("#aGo");
    if (button) button.disabled = !ready();
  }

  async function press() {
    if (S.approved) return;
    const el = document.querySelector('.screen[data-step="rules"]:not(.out-fwd):not(.out-back) .inner');
    if (!ready()) {
      const g = el && el.querySelector(".gate");
      if (g) { g.classList.remove("nudge"); void g.offsetWidth; g.classList.add("nudge"); }
      return;
    }
    if (S.approving) return;
    S.approving = true;
    const button = el && el.querySelector("#aGo");
    if (button) {
      button.disabled = true;
      button.innerHTML = `<span class="spin"></span>Writing your rules into OBP...`;
    }
    try {
      await Leash.approve();
    } catch (e) {
      S.approving = false;
      if (button) { button.disabled = false; button.innerHTML = `Approve these rules ${kbd("Enter")}`; }
      const err = el && el.querySelector("#aErr");
      if (err) err.textContent = e.message;
      return;
    }
    S.approving = false;
    // Stay on Rules: the same mandate now includes the OBP calls and restricted view that enforce it.
    Leash.refresh();
  }

  function onKey(e) {
    if (e.key === "Enter" && e.target && e.target.type === "checkbox") { press(); return true; }
    if (e.key === " " && !S.approved && !(e.target && e.target.matches("input, button"))) {
      const box = document.querySelector("#aConfirm, #aOverrideOk");
      if (box) { box.checked = !box.checked; box.dispatchEvent(new Event("change")); return true; }
    }
    return false;
  }

  function keys() {
    if (S.approved) return [["Enter", "start shopping"], ["←", "back"]];
    return [["Enter", "approve rules"], ...(!unresolved() && ((anyNew() && !anyChanged()) || (anyChanged() && S.override)) ? [["Space", "tick the confirmation"]] : []), ["←", "back"]];
  }

  return { gate, actions, wire, press, onKey, keys };
})();
