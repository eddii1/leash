// Hosted demo: answers the console's API calls from data.json, which scripts/build_static.py recorded by
// driving the real server (recorded agent decisions, real guard and simulated-OBP enforcement).
"use strict";
window.LeashStatic = (() => {
  let data = null;
  let current = null;
  const ready = fetch("data.json").then((r) => r.json()).then((d) => { data = d; return d; });
  const realFetch = window.fetch.bind(window);
  const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });

  window.fetch = async (url, opts = {}) => {
    if (typeof url !== "string" || !url.startsWith("/api/")) return realFetch(url, opts);
    await ready;
    if (url === "/api/config") return json(data.config);
    if (url === "/api/mandate") {
      const sentence = JSON.parse(opts.body || "{}").sentence;
      const id = Object.keys(data.scenarios).find((k) => data.scenarios[k].mandate.sentence === sentence);
      if (!id) return json({ detail: "This hosted demo replays recorded runs: keep the scenario's sentence." }, 422);
      current = id;
      return json({ mandate: data.scenarios[id].mandate, extraction: data.scenarios[id].extraction || null });
    }
    if (/^\/api\/mandate\/[^/]+\/verify(\?|$)/.test(url)) {
      const sc = data.scenarios[current];
      return json(sc.verified || { merchants: [], can_approve: true, stripe_mode: data.config.stripe_mode, mandate: sc.mandate });
    }
    if (/^\/api\/mandate\/[^/]+\/approve(\?|$)/.test(url)) return json(data.scenarios[current].approved);
    return json({ detail: "not available in the hosted demo" }, 404);
  };

  const RealES = window.EventSource;
  window.EventSource = class {
    constructor(url) {
      if (!url.startsWith("/api/run")) return new RealES(url);
      const q = new URLSearchParams(url.split("?")[1]);
      const run = data.scenarios[q.get("scenario_id")]?.runs[q.get("setting")];
      this.timers = [];
      const speed = Math.max(0.05, Number(new URLSearchParams(location.search).get("speed")) || 1);
      let t = 200;
      for (const ev of run || [{ type: "error", message: "No recorded run for this setting." }, { type: "done", balance: "500", ledger: [], receipt: { head: "", verified: false, events: 0, link: null } }]) {
        t += (ev.type === "step" ? (ev.action === "open" ? 1100 : 1500) : ev.type === "payment" ? 500 : 300) * speed;
        this.timers.push(setTimeout(() => this.onmessage && this.onmessage({ data: JSON.stringify(ev) }), t));
      }
    }
    close() { (this.timers || []).forEach(clearTimeout); }
  };

  return { home: (id) => (data && data.scenarios[id] ? data.scenarios[id].home : "about:blank") };
})();
