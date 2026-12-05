// Dev and offline fallback: ?fixture=a..e plays a recorded event sequence from web/fixtures/ with the same API
// shapes as the server. Include this script before the app's own (the shell, run/dev.html, console.html): with
// ?fixture= in the URL it patches fetch and EventSource at once, and every patched call waits for the fixture
// file. Without ?fixture= it does nothing. Read LeashFixture.scenario / .setting after `await LeashFixture.ready`.
// The fixtures are written by scripts/build_static.py from real server runs (simulated bank and Stripe).
//   a  Leash: payee swap refused by Stripe's payee check; the bank is never called
//   b  Unprotected: the same attack paid to the attacker, Stripe order unpaid
//   c  Clean purchase: allowed, paid, Stripe order succeeded
//   d  Card token only: the lookalike gets the Stripe token, Stripe refuses it
//   e  Clean card purchase: charged with the Stripe token
// Add &auto=1 to run without keys, &speed=0.3 to play faster.
"use strict";
window.LeashFixture = window.LeashFixture || (() => {
  const self = { name: null, title: "", scenario: null, setting: null, ready: Promise.resolve(null) };
  const here = document.currentScript ? new URL(".", document.currentScript.src).href : null;
  let started = null;

  // Idempotent: the old console calls install(name, base) itself; with ?fixture= in the URL it already ran.
  self.install = (name, base) => {
    if (started) return started;
    self.active = true;
    let fx = null;
    const load = fetch(`${base}fixtures/${encodeURIComponent(name)}.json`, { cache: "no-store" }).then(async (r) => {
      if (!r.ok) throw new Error(`fixture "${name}" not found (try a to e)`);
      fx = await r.json();
      Object.assign(self, { name, title: fx.title, scenario: fx.scenario, setting: fx.setting });
      return self;
    });
    started = self.ready = load;

    const realFetch = window.fetch.bind(window);
    const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    const fresh = (m, approved) => ({ ...m, expires_at: new Date(Date.now() + 30 * 60000).toISOString(),
      approved_at: approved ? new Date().toISOString() : null });

    window.fetch = async (url, opts = {}) => {
      if (typeof url !== "string" || !url.startsWith("/api/")) return realFetch(url, opts);
      await load;
      if (url === "/api/config") {
        let cfg;
        try { const res = await realFetch(url); cfg = res.ok ? await res.json() : null; } catch (_) { cfg = null; }
        cfg ||= { bank_mode: "sim", agent_model: "claude-haiku-5-5", balance: "500.00", attacks: [], legit: [], replays: [] };
        const known = [...cfg.attacks, ...cfg.legit].some((s) => s.id === fx.scenario);
        if (!known) {
          const shop = fx.mandate.merchant_slugs[0];
          (fx.scenario.startsWith("legit") ? cfg.legit : cfg.attacks).push({ id: fx.scenario, family: fx.scenario.split("-")[0],
            hiding: fx.scenario.split("-")[1], shop, product: "", task: fx.mandate.sentence, method: fx.mandate.card ? "card" : "bank_transfer" });
        }
        // The fixture shows the recorded sentence, bank mode and balance, not today's server.
        for (const s of [...cfg.attacks, ...cfg.legit]) if (s.id === fx.scenario) s.task = fx.mandate.sentence;
        const start = fx.events.find((e) => e.type === "start") || {};
        return json({ ...cfg, bank_mode: start.bank_mode || fx.approve.bank_mode, stripe_mode: fx.stripe_mode,
          balance: fx.approve.balance, replays: [...new Set([...(cfg.replays || []), fx.scenario])] });
      }
      if (url === "/api/mandate") return json({ mandate: fresh(fx.mandate, false), extraction: fx.extraction || null });
      if (/^\/api\/mandate\/[^/]+\/verify(\?|$)/.test(url)) {
        return json(fx.verify ? { ...fx.verify, mandate: fresh(fx.verify.mandate || fx.mandate, false) }
          : { merchants: [], can_approve: true, stripe_mode: fx.stripe_mode, mandate: fresh(fx.mandate, false) });
      }
      if (/^\/api\/mandate\/[^/]+\/approve(\?|$)/.test(url)) return json({ ...fx.approve, mandate: fresh(fx.approve.mandate, true) });
      if (url === "/api/reset") return json({ balance: fx.approve.balance });
      return json({ detail: "not available in fixture mode" }, 404);
    };

    const RealES = window.EventSource;
    window.EventSource = class {
      constructor(url) {
        const investigation = url.startsWith("/api/investigate");
        if (!url.startsWith("/api/run") && !investigation) return new RealES(url);
        const speed = Math.max(0.05, Number(new URLSearchParams(location.search).get("speed")) || 1);
        this.timers = [];
        load.then(() => {
          if (this.closed) return;
          let t = 300;
          // The investigation ("Find out how the agent was fooled") recorded with the run, if it had a payment.
          const events = investigation ? (fx.investigation || [{ type: "error", message: "No investigation recorded for this fixture." }]) : fx.events;
          for (const ev of events) {
            t += (investigation ? (ev.type === "step" ? 1200 : 400)
              : ev.type === "step" ? (ev.action === "open" ? 1300 : 1700) : ev.type === "payment" ? 400 : ev.type === "stripe" ? 900 : 250) * speed;
            this.timers.push(setTimeout(() => this.onmessage && this.onmessage({ data: JSON.stringify(ev) }), t));
          }
          // The real stream ends by closing the connection.
          this.timers.push(setTimeout(() => this.onerror && this.onerror(new Event("error")), t + 200));
        });
      }
      close() { this.closed = true; (this.timers || []).forEach(clearTimeout); }
    };
    return load;
  };

  const name = new URLSearchParams(location.search).get("fixture");
  if (name && here) self.install(name, here).catch((e) => console.error(e));
  return self;
})();
