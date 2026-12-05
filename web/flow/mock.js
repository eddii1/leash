"use strict";
// ?mock=1: answers the mandate API from the fixtures in flow/mock/ so screens 1-5 run without the backend.
// /api/config comes from the server when it answers, else from mock/config.json. Tiers: ?tier=known|new|changed
// (default known); "Simulate an IBAN change" or the trust-iban_changed scenario gives CHANGED.
window.LeashMock = (() => {
  const realFetch = window.fetch.bind(window);
  const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
  const wait = (ms) => new Promise((r) => setTimeout(r, ms * (Number(new URLSearchParams(location.search).get("speed")) || 1)));
  let fx = {}, cfg = null, tier = "KNOWN";
  const drafts = {};
  let n = 0;

  // The Stripe calls a real verify / history makes, shaped like the server's `stripe_calls`.
  function mockCalls(item, which) {
    const st = item.stripe || {}, h = item.your_history || {}, cus = st.customer || "cus_mock";
    const iban = st.iban || "";
    const piN = h.payments || 0;
    const pis = Array.from({ length: piN }, (_, i) => ({ id: `pi_mock${i}`, amount: 2400, currency: "eur", status: "succeeded",
      metadata: { merchant: item.slug, order_ref: `BR-5${3190 + i}` } }));
    const calls = {
      stripe: [
        { step: "Find the shop's Stripe customer", method: "GET", path: "/v1/customers/search", params: { query: `metadata['merchant']:'${item.slug}'`, limit: 1 },
          status: 200, ms: 212, response: { object: "search_result", data: [{ id: cus, object: "customer", name: item.name, metadata: { merchant: item.slug } }], has_more: false },
          dashboard_url: null, mode: "sim", result: `found ${item.name} (${cus})` },
        { step: "Read the bank account Stripe holds for it", method: "POST", path: `/v1/customers/${cus}/funding_instructions`,
          params: { bank_transfer: { type: "eu_bank_transfer", eu_bank_transfer: { country: "IE" } }, currency: "eur", funding_type: "bank_transfer" },
          status: 200, ms: 187, response: { object: "funding_instructions", bank_transfer: { financial_addresses: [{ type: "iban", iban: { iban, bic: st.bic, account_holder_name: st.account_holder_name, country: "IE" } }] } },
          dashboard_url: null, mode: "sim", result: `IBAN ${iban.slice(0, 4)} … ${iban.slice(-4)}` },
      ],
      hist: [
        { step: "Your past payments to this shop", method: "GET", path: "/v1/payment_intents/search",
          params: { query: `customer:'cus_you' AND metadata['merchant']:'${item.slug}'`, limit: 100 }, status: 200, ms: 341,
          response: { object: "search_result", data: pis, has_more: false }, dashboard_url: null, mode: "sim",
          result: piN ? `${piN} payment${piN === 1 ? "" : "s"}` : "no payments" },
      ],
      record: [
        { step: "The shop's record in this Stripe account", method: "GET", path: "/v1/payment_intents/search",
          params: { query: `metadata['merchant']:'${item.slug}' AND status:'succeeded'`, limit: 100 }, status: 200, ms: 296,
          response: { object: "search_result", data: Array.from({ length: 14 }, (_, i) => ({ id: `pi_rec${i}`, amount: 1800 + i * 100, status: "succeeded" })), has_more: false },
          dashboard_url: null, mode: "sim", result: (item.merchant_record || {}).payments != null ? `${item.merchant_record.payments} succeeded payments` : "" },
      ],
    };
    return which ? calls[which] : [...calls.hist, ...calls.stripe, ...calls.record];
  }

  async function install(base, params) {
    tier = (params.get("tier") || "known").toUpperCase();
    const [verify, approve, config] = await Promise.all(["verify", "approve", "config"].map((f) => realFetch(base + f + ".json").then((r) => r.json())));
    fx = { verify, approve };
    cfg = config;
    window.fetch = handle;
  }

  // A small, deterministic reading of the sentence: the shop it names, the amount, card or not.
  function compile(sentence, chosen) {
    const ms = cfg.merchants;
    let m = chosen && chosen.length ? ms.find((x) => x.slug === chosen[0]) : ms.find((x) => sentence.toLowerCase().includes(x.name.toLowerCase()));
    if (!m) {
      const said = (sentence.match(/\b(?:from|at)\s+([A-Z][\w']*(?:\s+[A-Z][\w']*)*)/) || [])[1];
      return { status: 422, body: { detail: "I could not match a merchant your bank knows.", unknown_merchants: said ? [said] : [] } };
    }
    const amt = sentence.match(/(?:(?:up to|max|under|no more than|budget)\s+)?(\d+(?:[.,]\d+)?)\s*(?:euros?|eur|€)?(?:\s+max)?/i);
    if (!amt) return { status: 422, body: { detail: "Please say how much you allow." } };
    const cap = amt[1].replace(",", ".");
    const card = /\bpay(?:ing)?\s+(?:by|with)\s+(?:my\s+)?(?:credit\s+|debit\s+)?card\b/i.test(sentence);
    const sc = [...cfg.attacks, ...cfg.legit].find((s) => s.task === sentence);
    const product = sc ? sc.product.replace(/-/g, " ") : sentence.replace(/^(buy|get|order)\s+(me\s+)?(the\s+|a\s+)?/i, "").split(/\s+from\s+/i)[0];
    const expires = new Date(Date.now() + 30 * 60000).toISOString();
    const id = `m-mock${String(++n).padStart(3, "0")}`;
    const mandate = {
      id, sentence, merchant_slugs: [m.slug], payees: [{ name: m.name, iban: m.iban, counterparty_id: null }], items: [product],
      max_per_payment: cap, max_total: cap, max_payments: 1, currency: "EUR", expires_at: expires, approved_at: null,
      plain_words: `Pay only ${m.name}, at most €${cap} in one payment.`, spent: "0", payments_made: 0, stripe: null, card, verification: null,
    };
    const extraction = {
      merchants: [{ slug: m.slug, name: m.name, named_as: chosen ? "" : m.name, matched: chosen ? "inferred" : "named" }],
      product, price_cap: cap, per_payment: cap, payments: 1, expires_at: expires, expires_in_minutes: 30,
      how: { amount: `your words: '${amt[0].trim()}' (the model agreed)`, merchant: `your words: '${m.name}'`,
        payments: "1: you did not ask for more (default)", expiry: "30 minutes: you did not say (default)",
        product: "the model's reading of your words", reader: "mock" },
      method: card ? "card" : "bank_transfer", unknown_merchants: [],
    };
    drafts[id] = { mandate, extraction, merchant: m };
    return { status: 200, body: { mandate, extraction } };
  }

  const swap = (o, m) => JSON.parse(JSON.stringify(o).replaceAll("Bottega Rossi", m.name).replaceAll("bottega-rossi", m.slug));

  async function handle(url, opts = {}) {
    if (typeof url !== "string" || !url.startsWith("/api/")) return realFetch(url, opts);
    const path = url.split("?")[0];
    const q = new URLSearchParams(url.split("?")[1] || "");
    const body = opts.body ? JSON.parse(opts.body) : {};
    if (path === "/api/config") {
      try { const r = await realFetch(url, opts); if (r.ok) { cfg = await r.clone().json(); return r; } } catch (e) { /* offline */ }
      return json(cfg);
    }
    if (path === "/api/mandate") {
      await wait(700);
      const r = compile(body.sentence || "", body.merchants);
      return json(r.body, r.status);
    }
    if (path === "/api/merchants/lookup") {
      const name = q.get("name") || "";
      const near = cfg.merchants.filter((m) => m.name.split(" ")[0].toLowerCase() === name.split(" ")[0].toLowerCase());
      return json({ slug: null, name, named_as: name, candidates: near.map((m) => ({ slug: m.slug, name: m.name, customer: "cus_mock", score: 0.9, in_directory: true, dashboard_url: null })),
        hold_reason: near.length ? `"${name}" is not a merchant Leash knows.` : `Stripe knows no merchant called "${name}" among the shops you pay through Stripe.` });
    }
    let hm = path.match(/^\/api\/history\/([^/]+)$/);
    if (hm) {
      // Your past payments to the shop, as GET /api/history/{slug} gives them (mock: from the tier).
      await wait(500);
      const m = cfg.merchants.find((x) => x.slug === hm[1]) || { name: hm[1], slug: hm[1] };
      const t = q.get("simulate") === "iban_changed" ? "CHANGED" : tier;
      const v = swap(fx.verify[t] || fx.verify.KNOWN, m);
      const h = v.your_history;
      const iban = h.last_iban || v.stripe.iban;
      const day = (d) => new Date(Date.UTC(2026, 11, d, 9 + d * 2, 14 + d)).toISOString();
      const items = [["Lamy T10 blue cartridges", "BR-53190", 2, "18.00"], ["A5 dotted notebook", "BR-53311", 3, "30.00"], ["Lamy Safari, charcoal", "BR-53409", 4, "24.00"]];
      const payments = h.payments ? items.slice(0, h.payments).reverse().map(([product, ref, d, amount], i) => ({
        date: day(d), amount, currency: "eur", iban: `${iban.slice(0, 2)}..${iban.slice(-4)}`, iban_full: iban, status: "succeeded",
        product, order_ref: ref, payment_intent: `pi_mock${i}${d}`, dashboard_url: null, via: "bank transfer" })) : [];
      return json({ merchant: m.name, tier: t, summary: h.summary, total: h.total, payments,
        ibans_seen: payments.length ? [{ iban: `${iban.slice(0, 2)}..${iban.slice(-4)}`, iban_full: iban, first: day(2), last: day(4), count: payments.length }] : [],
        source: "Stripe PaymentIntents of your customer for this shop (mock data)", stripe_calls: mockCalls(v, "hist") });
    }
    let mm = path.match(/^\/api\/mandate\/([^/]+)\/verify$/);
    if (mm) {
      const d = drafts[mm[1]];
      if (!d) return json({ detail: "unknown mandate" }, 404);
      await wait(1100);
      const t = q.get("simulate") === "iban_changed" ? "CHANGED" : tier;
      const item = swap(fx.verify[t] || fx.verify.KNOWN, d.merchant);
      if (t !== "CHANGED") item.simulated = null;
      item.stripe_calls = mockCalls(item);
      d.verify = item;
      d.mandate.payees = [{ name: d.merchant.name, iban: item.stripe.iban, counterparty_id: null }];
      return json({ merchants: [item], can_approve: !item.hold_reason, stripe_mode: "sim", mandate: d.mandate });
    }
    mm = path.match(/^\/api\/mandate\/([^/]+)\/approve$/);
    if (mm) {
      const d = drafts[mm[1]];
      if (!d) return json({ detail: "unknown mandate" }, 404);
      const it = d.verify;
      if (it && it.your_history.tier === "CHANGED" && !body.override_changed) return json({ detail: `HOLD: ${it.hold_reason}` }, 409);
      if (it && it.needs_confirmation && !body.confirm_new) return json({ detail: it.confirm_reason }, 409);
      await wait(900);
      const res = swap(d.mandate.card ? fx.approve.card : fx.approve.bank, d.merchant);
      const iban = it && it.simulated ? it.simulated.real_iban : (it ? it.stripe.iban : d.merchant.iban);
      const mandate = { ...d.mandate, approved_at: new Date().toISOString(),
        payees: [{ name: d.merchant.name, iban: d.mandate.card ? d.merchant.iban : iban, counterparty_id: "cp-0001" }] };
      res.mandate = mandate;
      res.bank.counterparties = mandate.payees;
      res.bank.limits = { per_payment: mandate.max_per_payment, total: mandate.max_total, payments: mandate.max_payments };
      const cap = Number(mandate.max_per_payment).toFixed(2);
      res.bank.obp = JSON.parse(JSON.stringify(res.bank.obp).replaceAll("IE58IRBB93175812341174", mandate.payees[0].iban)
        .replaceAll("30.00", cap).replaceAll("m-mock001", mandate.id));
      for (const t of res.spt) { t.max_amount = t.amount = mandate.max_per_payment; t.expires_at = mandate.expires_at; }
      for (const s of res.stripe) s.iban = iban;
      return json(res);
    }
    return realFetch(url, opts);
  }

  return { install };
})();
