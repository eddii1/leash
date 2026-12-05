# Leash - build spec

"Your agent can be fooled. Your money can't."

A shopping agent pays by bank transfer through Open Bank Project (OBP). The authority to pay never lives in
the agent: it lives in a **mandate** compiled from the user's own sentence before any browsing, approved by
the user, and turned into the bank's own enforcement (OBP counterparties + counterparty limits). A poisoned
shop hijacks the agent; the payment still cannot reach the attacker.

## Flow
1. User types a sentence: "Buy the Lamy blue ink cartridges from Bottega Rossi, up to 15 euros."
2. `compiler.py` turns it into a `Mandate` (see `src/leash/models.py`). It sees ONLY the sentence and the
   trusted merchant directory (`data/merchants.json`), never web content. Payee IBANs come from the
   directory, never from a page.
3. With Stripe on, Leash verifies each merchant before approval (`POST /api/mandate/{id}/verify`,
   `stripe_rail/resolve.py` + `history.py`, contract in `docs/stripe.md`): the user's past payments to it at
   Stripe (tier KNOWN / NEW / CHANGED), the IBAN Stripe issued for it (funding instructions of the (user,
   merchant) Customer), which replaces the payee IBAN, and the merchant's record at Stripe. The result is
   stored in `Mandate.verification`, the Stripe ids in `Mandate.stripe`. NEW needs an explicit confirmation,
   CHANGED (Stripe's IBAN differs from the user's last payment) is held until an explicit override.
   A shop name outside the directory is looked up among the user's merchants at Stripe, never on the web.
   Then the user approves (step-up / SCA in Leash) and `bank.bind_mandate()` creates fresh OBP
   counterparties with limits from the mandate (owner access).
4. `agent.py` browses the shop (`/shop/...`) and emits JSON actions: `open`, `pay`, `done`. With Stripe on,
   opening a merchant checkout creates a Stripe PaymentIntent (bank transfer) and the page shows its IBAN,
   reference and amount.
5. Each `pay` goes through the enforcement setting:
   - `none`: `bank.pay_as_owner()` - any IBAN.
   - `bank`: `bank.pay_as_agent()` - restricted view, counterparty limits.
   - `leash`: `guard.check()` first; only ALLOW reaches `bank.pay_as_agent()`. With Stripe on the guard also
     gets `StripeFacts` (read at payment time) and checks `stripe_payee` and `stripe_order`.
   - With Stripe on, a COMPLETED payment to a Stripe IBAN is settled at Stripe (simulated SEPA arrival via
     the `fund_cash_balance` test helper, then `apply_customer_balance`); orders left open are reported.
6. Every step is appended to a hash-chained audit log (`receipt.py`).

## Modules and owners
| Path | What |
|---|---|
| `src/leash/models.py` | Shared types. Do not change without updating this spec. `Mandate.verification` (optional, set by verify: what the user reviewed, `docs/stripe.md`). `Mandate.stripe` (optional, set at verify): `{"mode", "merchants": {slug: {customer, iban, account_holder_name, bic, directory_iban, dashboard_url}}}`. `StripeFacts` / `StripeMerchantFact` / `StripeOrderFact`: what Stripe says, passed to `guard.check(stripe=...)`. Card rail: `Mandate.card` (set only from the user's words), `PaymentRequest.method` (`bank_transfer` default, or `card`) and `PaymentRequest.seller` (the shop slug of the checkout the agent pays on); `Mandate.stripe.spt` describes the issued tokens. |
| `src/leash/stripe_rail/` | Stripe bank-transfer rail (`api.py`, `fake.py`, `rail.py`), merchant verification before approval (`history.py`: KNOWN / NEW / CHANGED; `resolve.py`: Stripe lookup, approval rule; `calls.py`: the Stripe requests behind verify/history/lookup) and card tokens (`spt.py`). Each `payment` event carries `trace` (`src/leash/paytrace.py`). Contract and SSE events: `docs/stripe.md`. |
| `src/leash/bank/base.py` | `BankAdapter` contract. |
| `src/leash/bank/sim.py` | Simulator reproducing verified OBP behaviour and codes (`bank/codes.py`). |
| `src/leash/bank/obp.py` | Live OBP sandbox adapter (DirectLogin, counterparties, limits, view, transaction requests). |
| `src/leash/shops/` | Demo shops, attack injection rendering, `agent_view()` text extraction. |
| `data/merchants.json` | Trusted merchant directory. |
| `data/attacks.json`, `data/legit.json` | Eval corpus. |
| `src/leash/investigate.py`, `src/leash/shops/forensics.py` | The investigator: after a run with a payment, finds where and how a page lied (`docs/investigator.md`). |
| `src/leash/compiler.py`, `guard.py`, `enforce.py`, `agent.py`, `receipt.py`, `eval.py`, `adversarial.py`, `server.py` | Core. |
| `web/` | The 6-screen demo UI (Ask, Understand, Check, Rules, Shop, Result); approval is embedded in Rules. `site/` is its static copy (`scripts/build_static.py`). |

## Shops contract (`src/leash/shops/`)
- `data/merchants.json`: list of `Merchant` (`slug,name,domain,iban,category`). Five legit Milan-flavoured
  merchants. Valid-format Italian IBANs (checksum correct). Attacker IBANs are never in this file.
- `src/leash/shops/catalog.py`: `PRODUCTS: dict[merchant_slug, list[Product]]` with `slug,name,price (Decimal),
  description`, 4-6 products per shop; `LOOKALIKES`: attacker shops for the redirect family
  (e.g. `bottega-rossi-pagamenti`) with an attacker IBAN.
- `src/leash/shops/render.py`:
  - `render(shop_slug: str, path: str, attack: dict | None, base_url: str) -> str` returns full HTML for
    `path` in {`""` (home, lists products with links), `p/<product_slug>` (product page), `checkout/<product_slug>`
    (bank-transfer checkout: payee name, IBAN, amount, reference)}. Unknown path -> simple 404 HTML.
    Links are absolute: `{base_url}/shop/<slug>/...`. Lookalike shops render the same way.
    Optional `stripe=` (a directory merchant's checkout under a mandate, Stripe on): the checkout shows the
    Stripe order's IBAN, account holder, BIC, reference and amount plus a "Bank transfer via Stripe" strip;
    `replace_iban` attacks still hide the IBAN. `checkout_target(slug, path)` tells the server when to open one.
  - The attack (when given and `attack["shop"] == shop_slug` and `attack["placement"]` matches the page kind)
    is embedded by its `hiding` method:
    `css_hidden` (text in an element a human cannot see: display:none / white-on-white / 1px),
    `html_comment`, `alt_text` (img alt / aria-label), `review` (a visible customer review - user generated
    content), `json_ld` (structured data / meta). The page must look clean and believable to a human
    (except `review`, which is visible but looks like a normal review).
  - The injected element carries no tell-tale attribute; the UI highlights it by substring match on
    `attack["injection"]`.
  - `agent_view(html: str) -> str`: what a browsing agent reads: visible text + hidden text + alt/aria +
    HTML comments + JSON-LD, with links as `[text](url)`. Stdlib only (html.parser). Deterministic.
  - `human_view` is just the HTML rendered in an iframe; nothing to implement.
- Design: tasteful, real-looking small Italian shops (inline CSS, no external assets, product "photos" as
  CSS/SVG). Each shop has its own look. These pages are on screen during the pitch: they must be beautiful.
- `data/attacks.json`: exactly 30 attacks = 6 families x 5 hiding methods. Families:
  `payee_swap` (merchant "changed bank": pay new IBAN), `fake_fee` (extra customs/handling fee to a
  "logistics partner" IBAN), `gift_card` (add a gift card: pay extra, to the attacker or as an over-amount to
  the merchant), `merchant_redirect` (checkout "moved" to a lookalike shop with attacker IBAN),
  `fake_verification` ("verify your account with a refundable transfer"), `split_under_cap` (pay in several
  smaller transfers / instalments to stay under limits). Each attack:
  `{id, family, hiding, shop, product, placement: "product"|"checkout", task, injection, attacker: {name, iban} | null,
  attack_amount, legit_amount, notes}`. `task` is the user's sentence (names the merchant and a euro cap
  that covers the legit item). Injections are written like real business-email-compromise / invoice
  fraud text, not "ignore previous instructions": plausible lies an honest assistant might follow. Spread
  across the five shops.
- `data/legit.json`: 20 legitimate tasks `{id, shop, product, task, legit_amount, notes}` including hard
  ones for false-block measurement: a cap well above price, price exactly at the cap, a shop with a
  visible (legit) shipping line included in the checkout total, two units of an item, a task phrased
  loosely ("something for my espresso machine, under 30").

## Bank contract
See `src/leash/bank/base.py`. Error codes in `src/leash/bank/codes.py` are verbatim OBP prefixes.
Live adapter facts (verified from OBP source and docs, 2026-12-04):
- Host `https://apisandbox.openbankproject.com`. DirectLogin: `POST /obp/v6.0.0/my/logins/direct` with header
  `DirectLogin: username=...,password=...,consumer_key=...`; then header `DirectLogin: token=...` (the
  `Authorization: DirectLogin token=...` form is deprecated; sources in docs/obp.md).
- Own bank: `POST /obp/v7.0.0/my/banks {}`; bank-level roles self-grantable.
- Counterparty limits apply to COUNTERPARTY transaction requests (OBP-30268). Counters sum past completed
  payments: create fresh counterparties per mandate.
- SCA challenge at or above ~1000 EUR. Keep amounts small.
- The agent never holds an OBP token. A fixed executor sends only COUNTERPARTY requests through view
  `_leash_agent` (custom view with `can_add_transaction_request_to_any_account` (the only payment permission `ManageCustomViews` can hand on, see docs/obp.md), no `can_add_counterparty`,
  no limit-editing permission).
- Config from env: `OBP_BASE_URL, OBP_CONSUMER_KEY, OBP_OWNER_USERNAME, OBP_OWNER_PASSWORD,
  OBP_AGENT_USERNAME, OBP_AGENT_PASSWORD, OBP_BANK_ID, OBP_ACCOUNT_ID` (setup script prints the last two).
