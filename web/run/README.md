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

## How the page hides it (L)

Clicking the red "The lie on this page" card, or L, opens the checkout's real source (fetched from the page
the lie was on) in a code panel over the agent pane, scrolled to the injected text (red) and to what hides it
(amber): the `style` attribute, the `<!-- -->` markers, the `alt`/`content` attribute, the JSON-LD script and
key. The technique is read from the source itself, so it works for every hiding the shops render
(css_hidden in its three variants, html_comment, alt_text, json_ld incl. meta description, review).
"Reveal on the page" (H) undoes the hiding inside the shop iframe and outlines it in red; if the agent has
moved on, the frame goes back to the lie's page first. Esc closes.

## Re-runs use a fresh copy

Mandate usage carries over, so a second run under the same mandate would fail on budget and count instead of
on the attack. After a run that used it, run.js compiles, verifies and approves a fresh copy with the same
decisions (confirm_new / override_changed) and runs on that. Same for "Clean purchase" (C), which approves
the matching legit scenario. Demo shortcut: the user approved the first copy only.

## Keys

run.js listens on `document` and claims its keys (preventDefault + stopPropagation) only while its host is
visible and focus is not in an input. Shop: 1 2 3 4 (setting), R run, V what the agent reads, Z zoom,
L how the page hides it, H reveal on the page, I full verdict, D details, Esc close. Result: Left back to the shop, R run again with the other setting,
C clean purchase, 1/3 pick a setting and go back. With the shell present, Enter / Right / N are left to the
shell, except Enter / Right while the verdict card is open. Footer hints go through `Leash.screen(name, {keys})`
and `Leash.renderKeys()`.

## Fixtures and the hosted copy

`fixture.js` must load before the app's scripts. With `?fixture=a..e` it patches fetch and EventSource; read
`LeashFixture.scenario` / `.setting` after `await LeashFixture.ready`. `scripts/build_static.py` copies the
shell, `theme.css`, `flow/` and `run/` (not this README or `dev.html`) into `site/`, makes paths relative and puts
`static.js` and `fixture.js` before the first script.
