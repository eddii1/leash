# run/ - screens 6 (Shop) and 7 (Result)

`run.js` + `run.css` render the two run screens into a host element. The shell (`web/index.html`, `shell.js`)
mounts them on screen 6; `dev.html` mounts them alone (served at `/static/run/dev.html`).
Everything is scoped under `.lr`; nothing leaks into the shell. Colours, type and radii come from
`../theme.css` (load it before `run.css`); run.css keeps only layout and component rules.

## Mount

```js
LeashRun.mount(hostEl, {
  config,        // GET /api/config
  mandate,       // the APPROVED mandate (approve response .mandate)
  approve,       // the full approve response (bank mode, balance, stripe order)
  scenario,      // scenario object from config, or its id
  setting,       // "none" | "leash" | "bank" | "guard"   (default "leash")
  replay,        // true: recorded agent, live enforcement. Default: static, ?replay=1 or a fixture
  autorun,       // true: start the run at once
  view,          // "shop" | "result"
  onResult(r),   // a run finished: r is the summary below
  onView(v),     // "shop" | "result" (the shell moves its step bar)
  onNewPurchase()// N / "New purchase": back to screen 1 (default Leash.newPurchase(), else reload)
});
LeashRun.show("shop" | "result");  LeashRun.run();  LeashRun.unmount();
LeashRun.history();  LeashRun.clearHistory();   // sessionStorage "leash.run.v1"
```

Steps 1-4 must have run before mount: `POST /api/mandate`, `POST /api/mandate/{id}/verify`, then
`POST /api/mandate/{id}/approve` with `confirm_new: true` for a NEW merchant (see `dev.html`).

## onResult(r)

`{scenario, setting, card, attack, clean, verdict: {cls, word, by, line}, merchant, attacker, merchantPaid,
bank: {moved, before, after, mode}, cardCharge, stripe: {stage, id, reference, amount, dashboard_url, live,
paidElsewhere, paidTo}, token, receipt, mandateSpent, mandatePayments, maxTotal, maxPayments, payments[]}`.
`verdict.cls` is `stolen | paid | refused | hold | none`.

## The payment moment

The stream stops at the agent's PAY step and shows, inside the step, your rules next to what the agent asked
(payee, IBAN, amount, Stripe's order total; by card: shop, amount, card token), each rule tagged with where it
came from (your words, Stripe, your bank). Matches are quiet, differences red. Then the verdict line and the
bank's (or Stripe's) own answer. The full verdict card opens only on demand: I, or "Expand" on the block.

## The investigator (F), then how the page hides it (L)

Nothing about the lie shows during the run: no lie card, no highlight or dot on "What the agent reads". After
the run, "Find out how the agent was fooled" (F) starts the investigator. With `investigate_url` on the
`done` event it streams that EventSource (`leash.investigate`: `start {engine, model}`, `step {thought, tool,
args, result_summary}`, `finding {thought, finding: {technique, label, explanation, page, evidence:
{hidden_text, hidden_line, hidden_snippet, hiding_snippet, hiding_line}, attacker_iban, confidence, engine}}`,
`done`, `error`). The header names the model ("claude-..., live" or "recorded"); engine "rules" shows
"Leash investigator (offline rules)". Without the URL (the hosted copy, fixtures) a rules-based reader runs in
the browser on the page sources the agent read, labelled "(offline rules)": it searches for the attacker's
IBAN or shop, follows a lookalike shop back to the page that sent the agent there, and classifies what hides
the hit. Confidence is shown only when a model gives it. Only on an error, or a finding without evidence,
does it fall back to the test case's recorded injection.

The finding drives the lie card, the highlight in "What the agent reads", the source view (L: red = the hidden
text, amber = what hides it) and "Reveal on the page" (H), which undoes the hiding inside the shop iframe.

## Details (D)

A plain sentence, then tabs: your bank (OBP request and response, or "Never sent" with the transfer Leash
stopped), Stripe (each call, dashboard links), Checks, Log. From `payment.trace` when the server sends it,
otherwise a preview built from the run's own events (marked as such).

## Re-runs use a fresh copy

Mandate usage carries over, so a second run under the same mandate would fail on budget and count instead of
on the attack. After a run that used it, run.js compiles, verifies and approves a fresh copy with the same
decisions (confirm_new / override_changed) and runs on that. Same for "Clean purchase" (C), which approves
the matching legit scenario. Demo shortcut: the user approved the first copy only.

## Keys

run.js listens on `document` and claims its keys (preventDefault + stopPropagation) only while its host is
visible and focus is not in an input. Shop: 1 2 3 4 (setting), R run, V what the agent reads, Z zoom,
F find out how the agent was fooled, L how the page hides it, H reveal on the page, I full verdict, D details, Esc close. Result: Left back to the shop, R run again with the other setting,
C clean purchase, 1/3 pick a setting and go back. With the shell present, Enter / Right / N are left to the
shell, except Enter / Right while the verdict card is open. Footer hints go through `Leash.screen(name, {keys})`
and `Leash.renderKeys()`.

## Fixtures and the hosted copy

`fixture.js` must load before the app's scripts. With `?fixture=a..e` it patches fetch and EventSource; read
`LeashFixture.scenario` / `.setting` after `await LeashFixture.ready`. `scripts/build_static.py` copies the
shell, `theme.css`, `flow/` and `run/` (not this README or `dev.html`) into `site/`, makes paths relative and puts
`static.js` and `fixture.js` before the first script.
