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
    if (/history|payment_intents/.test(s)) return "hist";
    if (/customer|funding|bank_account|payment_method|cash_balance|lookup/.test(s)) return "stripe";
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

  function jsonHtml(v) {
    const out = [];
    const scalar = (x) => typeof x === "string" ? `<span class="js">"${esc(x)}"</span>` : typeof x === "number" ? `<span class="jn">${x}</span>`
      : `<span class="jb">${x === null || x === undefined ? "null" : x}</span>`;
    const walk = (x, ind, key, last) => {
      const pad = "  ".repeat(ind);
      const pre = pad + (key != null ? `<span class="jk">"${esc(key)}"</span>: ` : "");
      const comma = last ? "" : ",";
      if (x && typeof x === "object") {
        const arr = Array.isArray(x);
        const es = arr ? x.map((y) => [null, y]) : Object.entries(x);
        if (!es.length) { out.push(`${pre}${arr ? "[]" : "{}"}${comma}`); return; }
        out.push(pre + (arr ? "[" : "{"));
        es.forEach(([k, y], i) => walk(y, ind + 1, k, i === es.length - 1));
        out.push(pad + (arr ? "]" : "}") + comma);
      } else out.push(pre + scalar(x) + comma);
    };
    walk(v, 0, null, true);
    return out.map((l) => `<span class="jl">${l}</span>`).join("");
  }

  function line(c, i) {
    const ok = c.status == null || c.status < 400;
    const meta = [c.status, c.ms != null ? `${Math.round(c.ms)} ms` : null].filter((x) => x != null).join(" · ");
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

  // The compact strip under the Check cards. Lines start hidden; reveal(strip, bucket) shows them in step.
  function strip(calls) {
    if (!calls.length) return "";
    return `<section class="scalls" aria-live="polite">
      <div class="shead">${icon("stripe", "logo")}<span>What Leash asked Stripe</span><span class="smode">${esc(modeOf(calls))}</span>
        <button class="link sexp" data-calls-expand>Expand ${Leash.util.kbd("E")}</button></div>
      <div class="slines">${calls.map((c, i) => line(c, i).replace('class="scl"', `class="scl wait" data-b="${bucket(c)}"`)).join("")}
        <div class="smore" hidden></div></div>
    </section>`;
  }

  function reveal(root, b) {
    const box = root && root.querySelector(".scalls");
    if (!box) return;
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

  return { bucket, forMerchant, plain, strip, reveal, list };
})();
