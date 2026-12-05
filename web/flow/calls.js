"use strict";
// "What Leash asked Stripe": the real Stripe API calls behind a check, so people can see they happen.
// Input: `stripe_calls` [{step, method, path, params, status, ms, response, dashboard_url, mode, result?}] from
// verify (per merchant or top-level), GET /api/history/{slug} and the merchant lookup.
// Two views: a compact strip (one plain line per call) and the expanded list (request params + trimmed response
// in the navy code panel, "Open in Stripe" when the call has a dashboard_url).
window.LeashCalls = (() => {
  const { esc, icon, dots } = Leash.util;
  const STRIP_MAX = 4; // lines the strip shows before it folds the rest into "+N more"

  // Which card a call belongs to, so the strip fills in step with the cards.
  function bucket(c) {
    if (c.card) return c.card;
    const s = `${c.step || ""} ${c.path || ""}`.toLowerCase();
    if (/merchant[_ ]record|record/.test(s)) return "record";
    if (/history|past payment|payment_intents/.test(s)) return "hist";
    if (/customer|funding|iban|bank account|bank_account|payment_method|cash_balance|lookup/.test(s)) return "stripe";
    return "record";
  }

  // The calls for one verified merchant: its own list, or the top-level list filtered by slug when tagged.
  function forMerchant(v, it) {
    if (it && Array.isArray(it.stripe_calls)) return it.stripe_calls;
    const all = (v && v.stripe_calls) || [];
    return all.filter((c) => !c.merchant || !it || c.merchant === it.slug);
  }

  function findKey(o, key, depth = 0) {
    if (!o || typeof o !== "object" || depth > 6) return undefined;
    if (key in o && o[key] != null && typeof o[key] !== "object") return o[key];
    for (const v of Object.values(o)) { const r = findKey(v, key, depth + 1); if (r !== undefined) return r; }
    return undefined;
  }

  // One plain result per call: the server's own words when it gives them, else read from the response.
  function plain(c) {
    if (c.result) return c.result;
    if (c.summary) return c.summary;
    const r = c.response;
    if (c.status >= 400) return (r && r.error && r.error.message) || "Stripe refused";
    if (r && Array.isArray(r.data)) {
      const n = r.data.length;
      if (/payment_intents/.test(c.path || "")) return `${n} payment${n === 1 ? "" : "s"}${r.has_more ? "+" : ""}`;
      if (/customers/.test(c.path || "") && n === 1) return `found ${r.data[0].name || r.data[0].id}${r.data[0].id ? ` (${r.data[0].id})` : ""}`;
      return n ? `${n} result${n === 1 ? "" : "s"}` : "nothing found";
    }
    const iban = findKey(r, "iban");
    if (iban) return `IBAN ${dots(iban)}`;
    if (r && r.id) return `${r.name ? `${r.name} ` : ""}(${r.id})`;
    return c.step || "";
  }

  // Long answers stay readable: arrays keep 3 items, long strings are cut, deep objects fold.
  function trim(v, depth = 0) {
    if (Array.isArray(v)) {
      const out = v.slice(0, 3).map((x) => trim(x, depth + 1));
      if (v.length > 3) out.push(`… ${v.length - 3} more`);
      return out;
    }
    if (v && typeof v === "object") {
      if (depth > 4) return "{…}";
      return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, trim(x, depth + 1)]));
    }
    if (typeof v === "string" && v.length > 140) return `${v.slice(0, 137)}…`;
    return v;
  }

  // hl: keys to mark (the fields a production check compares), matched on the last path segment.
  // A check's `field` can name several paths in prose ("charges_enabled, requirements.disabled_reason"): every
  // identifier's last segment is a key to mark; words that are not keys in the JSON simply never match.
  const fieldKeys = (f) => (String(f || "").match(/[A-Za-z_][\w]*(?:\[\])?(?:\.[A-Za-z_][\w]*(?:\[\])?)*/g) || [])
    .map((t) => t.replace(/\[\]/g, "").split(".").pop());
  function jsonHtml(v, hl = new Set()) {
    const out = [];
    const scalar = (x) => typeof x === "string" ? `<span class="js">"${esc(x)}"</span>` : typeof x === "number" ? `<span class="jn">${x}</span>`
      : `<span class="jb">${x === null || x === undefined ? "null" : x}</span>`;
    const walk = (x, ind, key, last) => {
      const pad = "  ".repeat(ind);
      const pre = pad + (key != null ? `<span class="jk">"${esc(key)}"</span>: ` : "");
      const comma = last ? "" : ",";
      const mark = key != null && hl.has(key);
      if (x && typeof x === "object") {
        const arr = Array.isArray(x);
        const es = arr ? x.map((y) => [null, y]) : Object.entries(x);
        if (!es.length) { out.push([`${pre}${arr ? "[]" : "{}"}${comma}`, mark]); return; }
        out.push([pre + (arr ? "[" : "{"), mark]);
        es.forEach(([k, y], i) => walk(y, ind + 1, k, i === es.length - 1));
        out.push([pad + (arr ? "]" : "}") + comma, false]);
      } else out.push([pre + scalar(x) + comma, mark]);
    };
    walk(v, 0, null, true);
    return out.map(([l, m]) => `<span class="jl${m ? " cmp" : ""}">${l}</span>`).join("");
  }

  function line(c, i) {
    const ok = c.status == null || c.status < 400;
    // the simulator answers in-process, so its timings round to 0: say "<1 ms" rather than a suspicious 0
    const meta = [c.status, c.ms != null ? (c.ms < 1 ? "<1 ms" : `${Math.round(c.ms)} ms`) : null].filter((x) => x != null).join(" · ");
    return `<div class="scl" data-i="${i}" title="${esc(c.step || "")}">
      <span class="smeth m-${esc(String(c.method || "get").toLowerCase())}">${esc(c.method || "GET")}</span>
      <span class="spath">${esc(c.path || "")}</span>
      <span class="sres${ok ? "" : " bad"}">${esc(plain(c))}</span>
      <span class="sst${ok ? "" : " bad"}">${esc(meta)}</span>
    </div>`;
  }

  const modeOf = (calls) => {
    const m = (calls.find((c) => c.mode) || {}).mode;
    return m === "live" ? "Stripe test mode, live" : m === "sim" ? "Stripe simulator" : m || "";
  };

  // ---------- production (Stripe Connect): the calls and checks Leash would run, from flow/production.json ----------
  let prodP = null;
  function production() {
    const get = (u) => fetch(u, { cache: "no-cache" }).then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))));
    prodP = prodP || get("/static/flow/production.json")
      .catch(() => get("/static/flow/mock/production.stub.json").then((d) => ({ ...d, stub: true })))
      .catch(() => null);
    return prodP;
  }
  const lowerFirst = (t) => (t && /^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t || "");
  const acct = (c) => (c.headers || {})["Stripe-Account"];
  // In the strip the header chip only says that the call runs on the shop's account; the drawer shows the account id.
  function prodLine(c, i, full = false) {
    return `<div class="scl prod" data-i="${i}" title="${esc(c.step || "")}">
      <span class="smeth m-${esc(String(c.method || "get").toLowerCase())}">${esc(c.method || "GET")}</span>
      <span class="spath">${esc(c.path || "")}</span>
      <span class="sres">${esc(c.step || "")}</span>
      <span class="sacct${acct(c) ? "" : " plat"}" title="${esc(acct(c) ? `Stripe-Account: ${acct(c)}` : "Leash's platform account")}">${acct(c) ? `Stripe-Account${full ? ` <b>${esc(acct(c))}</b>` : ""}` : "platform"}</span>
    </div>`;
  }
  const checksOf = (p) => (p.checks_summary && p.checks_summary.length ? p.checks_summary
    : (p.calls || []).flatMap((c) => (c.checks || []).map((k) => ({ name: k.name, plain: `stops ${k.stops}`, source: `${c.method} ${c.path}` }))));

  function toggle(view, prod) {
    if (!prod) return "";
    return `<span class="seg" role="tablist" title="P">
      <button role="tab" data-calls-view="demo" class="${view === "prod" ? "" : "on"}">This demo</button>
      <button role="tab" data-calls-view="prod" class="${view === "prod" ? "on" : ""}">In production (Stripe Connect)</button>
      ${Leash.util.kbd("P")}</span>`;
  }

  // The compact strip under the Check cards. Demo lines start hidden; reveal(strip, bucket) shows them in step.
  function strip(calls, { view = "demo", prod = null } = {}) {
    if (!calls.length && !prod) return "";
    const expand = `<button class="link sexp" data-calls-expand>Expand ${Leash.util.kbd("E")}</button>`;
    if (view === "prod" && prod) {
      const cs = prod.calls || [], ks = checksOf(prod);
      return `<section class="scalls prod">
        <div class="shead">${icon("stripe", "logo")}<span>How it runs in production</span>${toggle(view, prod)}${expand}</div>
        <div class="sdesign">Production design. Not run in this demo.${prod.stub ? " (draft)" : ""}</div>
        <div class="sprod">
          <div class="slines">${cs.slice(0, STRIP_MAX).map((c, i) => prodLine(c, i)).join("")}${cs.length > STRIP_MAX ? `<div class="smore"><button class="link" data-calls-expand>+${cs.length - STRIP_MAX} more</button></div>` : ""}</div>
          <div class="schecks"><div class="sck-h">Checks Leash runs</div>
            ${ks.slice(0, STRIP_MAX).map((k) => `<div class="sck">${icon("ok")}<b>${esc(k.name)}</b><span>${esc(k.plain || "")}</span></div>`).join("")}
            ${ks.length > STRIP_MAX ? `<div class="smore"><button class="link" data-calls-expand>+${ks.length - STRIP_MAX} more</button></div>` : ""}</div>
        </div>
      </section>`;
    }
    return `<section class="scalls" aria-live="polite">
      <div class="shead">${icon("stripe", "logo")}<span>What Leash asked Stripe</span><span class="smode">${esc(modeOf(calls))}</span>${toggle(view, prod)}${calls.length ? expand : ""}</div>
      <div class="slines">${calls.length ? calls.map((c, i) => line(c, i).replace('class="scl"', `class="scl wait" data-b="${bucket(c)}"`)).join("")
        : `<div class="scl none">This server does not report its Stripe calls yet.</div>`}
        <div class="smore" hidden></div></div>
    </section>`;
  }

  // The production design in full: each call with its Stripe-Account header, params and an example response with
  // the compared fields marked, the checks it feeds and its Stripe docs page; then every check in one list.
  function prodList(prod) {
    const cs = prod.calls || [];
    return `<div class="sdesign big">Production design. Not run in this demo.${prod.stub ? " (draft until the reviewed version lands)" : ""}</div>
      ${prod.note && !/^Production design\. Not run in this demo\.?$/.test(prod.note.trim()) ? `<p class="note">${esc(prod.note)}</p>` : ""}
      <div class="scallist">
      <div class="label">The calls${cs.length ? ` · ${cs.length}` : ""}</div>
      ${cs.map((c, i) => {
        const hl = new Set((c.checks || []).flatMap((k) => fieldKeys(k.field)));
        const hasParams = c.params && Object.keys(c.params).length;
        return `
        <details class="scall"${i ? "" : " open"}>
          <summary>${prodLine(c, i, true)}</summary>
          <div class="scode">
            ${c.step ? `<div class="sstep">${esc(c.step)}</div>` : ""}
            ${acct(c) ? `<div class="shdr"><span class="jk">Stripe-Account</span>: <span class="js">${esc(acct(c))}</span></div>` : ""}
            <div class="spart">Request${hasParams ? "" : " · no parameters"}</div>
            ${hasParams ? `<pre class="json">${jsonHtml(trim(c.params), hl)}</pre>` : ""}
            ${c.response_example != null ? `<div class="spart">Example response</div><pre class="json">${jsonHtml(trim(c.response_example), hl)}</pre>` : ""}
            ${(c.checks || []).map((k) => `<div class="scheck">${icon("ok")}<span><b>${esc(k.name)}</b>: <code>${esc(k.field)}</code> against ${esc(k.compare_to)}. Stops ${esc(lowerFirst(k.stops))}.</span></div>`).join("")}
            ${c.doc_url ? `<a class="sopen" href="${esc(c.doc_url)}" target="_blank" rel="noopener">Stripe docs ${icon("ext")}</a>` : ""}
          </div>
        </details>`;
      }).join("")}
      </div>
      <div class="scallist">
        <div class="label">Checks Leash runs</div>
        <ul class="sckl">${checksOf(prod).map((k) => `<li><b>${esc(k.name)}</b><span>${esc(k.plain || "")}</span><code>${esc(k.source || "")}</code></li>`).join("")}</ul>
      </div>`;
  }

  function reveal(root, b) {
    const box = root && root.querySelector(".scalls");
    if (!box || box.classList.contains("prod")) return;
    box.querySelectorAll(`.scl.wait${b ? `[data-b="${b}"]` : ""}`).forEach((l) => { l.classList.remove("wait"); l.classList.add("in"); });
    const shown = [...box.querySelectorAll(".scl:not(.wait)")];
    shown.forEach((l, i) => { l.hidden = i >= STRIP_MAX - (shown.length > STRIP_MAX ? 1 : 0); });
    const more = box.querySelector(".smore");
    const extra = shown.filter((l) => l.hidden).length;
    more.hidden = !extra;
    more.innerHTML = extra ? `<button class="link" data-calls-expand>+${extra} more call${extra === 1 ? "" : "s"}</button>` : "";
  }

  // The expanded list: one collapsible block per call, request and response in the code panel.
  function list(calls, { open = false, title = "What Leash asked Stripe" } = {}) {
    if (!calls.length) return "";
    return `<div class="scallist">
      <div class="label">${esc(title)}<span class="smode">${esc(modeOf(calls))}</span></div>
      ${calls.map((c, i) => `
        <details class="scall"${open ? " open" : ""}>
          <summary>${line(c, i)}</summary>
          <div class="scode">
            ${c.step ? `<div class="sstep">${esc(c.step)}</div>` : ""}
            <div class="spart">Request${c.params && Object.keys(c.params).length ? "" : " · no parameters"}</div>
            ${c.params && Object.keys(c.params).length ? `<pre class="json">${jsonHtml(trim(c.params))}</pre>` : ""}
            <div class="spart">Response${c.response == null ? " · not kept" : ""}</div>
            ${c.response != null ? `<pre class="json">${jsonHtml(trim(c.response))}</pre>` : ""}
            ${c.dashboard_url ? `<a class="sopen" href="${esc(c.dashboard_url)}" target="_blank" rel="noopener">Open in Stripe ${icon("ext")}</a>` : ""}
          </div>
        </details>`).join("")}
    </div>`;
  }

  return { bucket, forMerchant, plain, strip, reveal, list, production, prodList };
})();
