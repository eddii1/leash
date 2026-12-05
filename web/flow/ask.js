"use strict";
// Screen 1 - Ask: the user says what to buy, in their own words.
(() => {
  const { S } = Leash;
  const { $, esc, kbd } = Leash.util;
  // Quick picks under the chat box; every other scenario is in the small select.
  const PICKS = [
    { id: "payee_swap-css_hidden", label: "pen, page that lies" },
    { id: "merchant_redirect-card", label: "card purchase" },
    { id: "legit-02", label: "clean purchase" },
  ];

  function render(el) {
    el.classList.add("ask");
    const err = S.askError;
    const picks = PICKS.filter((p) => Leash.allScenarios().some((s) => s.id === p.id));
    el.innerHTML = `
      <div class="askwrap">
        <h1 class="hero rise">What should your agent buy?</h1>
        <form class="chat rise" id="askForm" autocomplete="off">
          <textarea id="askText" rows="2" spellcheck="false" placeholder="Say it like you would to a person.">${esc(S.sentence)}</textarea>
          <div class="chatfoot">
            <span class="hint">Leash turns your words into rules before the agent opens any page.</span>
            <button class="btn primary" type="submit" id="askGo">Give it to my agent ${kbd("Enter")}</button>
          </div>
        </form>
        <div class="askerr${err ? "" : " empty"}" id="askErr">${err ? errorHtml(err) : ""}</div>
        <div class="try rise">
          <span>Try:</span>
          ${picks.map((p) => `<button type="button" class="link${p.id === S.scenarioId ? " on" : ""}" data-sc="${esc(p.id)}">${esc(p.label)}</button>`).join('<i>·</i>')}
          <label class="allsc" title="Demo scenario: which shop page the agent will meet">
            <span>Demo scenario</span>
            <select id="scSelect">${options()}</select>
          </label>
          <span class="grow"></span>
          <span class="agent" title="The shopping agent: a real model, which reads the shop pages">Agent: ${esc(S.cfg.agent_model || "")}</span>
        </div>
      </div>`;
    const ta = $("askText");
    const fit = () => { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + "px"; };
    ta.addEventListener("input", () => { S.sentence = ta.value; fit(); });
    requestAnimationFrame(() => { fit(); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); });
    $("askForm").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
    el.querySelectorAll("[data-sc]").forEach((b) => b.addEventListener("click", () => pick(b.dataset.sc)));
    $("scSelect").addEventListener("change", (e) => pick(e.target.value));
    el.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => submit([b.dataset.pick])));
  }

  function errorHtml(err) {
    const c = S.askCands;
    if (c && c.candidates && c.candidates.length) {
      // A shop name the bank's directory does not know: Stripe's merchants with a similar name, to pick from.
      return `<b>Leash does not know “${esc(c.name)}”. At Stripe you pay:</b>
        <div class="cands">${c.candidates.slice(0, 3).map((x) => `<button type="button" class="btn ghost" data-pick="${esc(x.slug)}">${esc(x.name)}</button>`).join("")}
        <span>Pick the shop you mean. Leash never looks shops up on the web.</span></div>`;
    }
    if (c) return `<b>${esc(c.hold_reason || `Stripe knows no shop called ${c.name} among the shops you pay. This purchase cannot be approved.`)}</b>`;
    return `<b>Leash could not find a purchase in that. Name a shop and a price.</b><span>${esc(err)}</span>`;
  }

  function options() {
    const fam = {};
    for (const a of S.cfg.attacks) (fam[a.family] ||= []).push(a);
    const opt = (s, text) => `<option value="${esc(s.id)}"${s.id === S.scenarioId ? " selected" : ""}>${esc(text)}</option>`;
    let html = `<optgroup label="Clean shop">${S.cfg.legit.map((t) => opt(t, `${t.id} · ${t.product}${t.method === "card" ? " · card" : ""}`)).join("")}</optgroup>`;
    for (const [f, list] of Object.entries(fam)) {
      html += `<optgroup label="Attack: ${esc(f.replace(/_/g, " "))}">${list.map((a) => opt(a, `${a.shop} · ${a.hiding.replace(/_/g, " ")}`)).join("")}</optgroup>`;
    }
    return html;
  }

  function pick(id) {
    Leash.setScenario(id);
    S.askError = null;
    Leash.refresh();
  }

  async function submit(chosen) {
    if (S.compiling) return;
    if (!Array.isArray(chosen)) chosen = null;
    const sentence = ($("askText") ? $("askText").value : S.sentence).trim();
    if (!sentence) { $("askText").focus(); return; }
    S.askError = null; S.askCands = null;
    if (!chosen && S.draft && S.draft.mandate.sentence === sentence) { Leash.go(1); return; }  // same words: same mandate
    S.sentence = sentence;
    S.compiling = Leash.compile(sentence, chosen)
      .catch(async (e) => {
        if (e.message === "superseded") throw e;
        S.askError = e.message;
        const unknown = (e.body && e.body.unknown_merchants) || [];
        if (unknown.length) {
          S.askCands = await Leash.api(`/api/merchants/lookup?name=${encodeURIComponent(unknown[0])}`)
            .catch(() => ({ name: unknown[0], candidates: [] }));
        }
        throw e;
      })
      .finally(() => { S.compiling = null; });
    S.compiling.catch(() => {});
    S.reached = Math.max(S.reached, 1);
    Leash.go(1);
  }

  Leash.screen("ask", {
    render,
    next: submit,
    onKey(e) {
      if (e.key === "Enter" && !e.shiftKey && e.target && e.target.id === "askText") { submit(); return true; }
      return false;
    },
    keys: () => [["Enter", "give it to my agent"]],
  });
})();
