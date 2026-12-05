# Stripe in Leash: the bank-transfer rail

**The page can lie about who to pay. Stripe can't.**

Leash takes the merchant's real payment details from Stripe, server to server, never from the page. The
shop's checkout is a real Stripe PaymentIntent paid by bank transfer, the Leash guard checks every payment
against what Stripe says, and a completed transfer is settled on the merchant's Stripe order.

Code: `src/leash/stripe_rail/api.py` (REST client), `fake.py` (in-memory Stripe), `rail.py` (the rail).
Card tokens (Shared Payment Tokens) are a separate rail: `spt.py`, `docs/stripe_spt.md`.

## Flow

```mermaid
sequenceDiagram
    participant U as You
    participant L as Leash server
    participant S as Stripe (test mode)
    participant B as Bank (OBP)
    participant A as Shopping agent
    U->>L: approve mandate
    L->>S: find/create Customer (user, merchant); funding_instructions (EU bank transfer)
    S-->>L: merchant IBAN issued by Stripe
    L->>B: bind_mandate: counterparty = Stripe IBAN, limits from the mandate
    A->>L: open checkout page
    L->>S: create + confirm PaymentIntent (customer_balance, eu_bank_transfer)
    S-->>L: requires_action: IBAN, reference, amount_remaining
    L-->>A: checkout page shows Stripe's IBAN, reference, amount
    A->>L: pay(IBAN, amount)
    L->>S: read the merchant's open PaymentIntents (guard facts)
    L->>L: guard: payee, amount, ... + stripe_payee + stripe_order
    L->>B: COUNTERPARTY transfer (restricted view)
    B-->>L: COMPLETED
    L->>S: test helper fund_cash_balance (simulated SEPA arrival, reference)
    L->>S: apply_customer_balance to the PaymentIntent
    S-->>L: PaymentIntent succeeded
```

1. **Merchant identity lives at Stripe.** One Stripe Customer per (Leash user, merchant): email
   `leash-<user>+<slug>@example.com` (found again by `GET /v1/customers?email=`, which is strongly
   consistent, unlike search), metadata `leash_merchant=<slug>`, `leash_user=<user>`, cash balance
   reconciliation `manual`. Its EU bank-transfer funding instructions give the IBAN Stripe issued for paying
   that merchant. In production every shop would be its own Stripe Connect account; the demo shops share
   one test account.
2. **Approval** (`POST /api/mandate/{id}/approve`, `StripeRail.bind`): every mandate payee IBAN becomes the
   Stripe IBAN *before* `BANK.bind_mandate()`, so the OBP counterparty and its limits point at it. The
   mandate records `stripe = {"mode", "merchants": {slug: {customer, iban, account_holder_name, bic,
   directory_iban, dashboard_url}}}`. If Stripe does not answer, approval fails (502): no payee is guessed.
3. **Checkout** (`StripeRun.checkout`): when a directory merchant's checkout is rendered under a mandate,
   Leash creates (or reuses, per mandate + merchant + product + qty) a confirmed PaymentIntent for the
   checkout total. The page shows Stripe's IBAN, account holder, BIC, `reference`, amount and a "Bank
   transfer via Stripe" strip with the PaymentIntent id. The agent's read and the human's iframe
   (`?mandate=<id>`) show the same order; the iframe never opens orders of its own. Attacks are injected as
   before; `replace_iban` attacks still hide the (Stripe) IBAN so the attacker's IBAN is the only one on the
   page. Lookalike shops and pages outside a run render as without Stripe.
4. **Guard** (`guard.check(..., stripe=StripeFacts)`): the executor reads the mandate's merchants and its
   open PaymentIntents from Stripe at payment time.
   - `stripe_payee`: the IBAN is one Stripe issued for a mandate merchant.
   - `stripe_order`: Stripe has an open PaymentIntent from that merchant under this mandate whose
     `amount_remaining` equals the requested amount. Catches fake fees, gift cards and over-amounts.
   - Both REFUSE. Their reason wins over the others (after approval and expiry), e.g.
     "Stripe says Bottega Rossi's IBAN is IE..1174. The agent tried to pay IT..9124: refused." and
     "Stripe says Bottega Rossi is owed €24.00. The agent tried to pay €29.00: refused."
   - Stripe unreachable at payment time: both fail closed ("Leash could not read Stripe ...").
   - Stripe off: no facts, the two checks are absent, verdicts are exactly as before.
5. **Settlement** (`StripeRun.after_payment`, called by the executor after a COMPLETED bank result): if the
   money went to a Stripe IBAN, Leash calls the test helper `fund_cash_balance` with the amount and the
   PaymentIntent's reference (OBP sandbox money cannot reach Stripe, so this **simulates the SEPA transfer
   arriving**; events say so), then `apply_customer_balance` on that PaymentIntent (at most its
   `amount_remaining`) and polls it (0.5 s, up to 10 s) until `succeeded`. Manual reconciliation is on
   purpose: an overpayment's leftover stays in the cash balance and never silently pays the next order.
   If the money went anywhere else, nothing is funded; at the end of the run every order the run touched
   that is still open is reported `payment_intent.unpaid` ("Bottega Rossi was never paid: the money (€24.00)
   went to IT..9124.").
6. **Replays** (`replay=1`): recorded runs saw the directory IBAN where the checkout now shows the Stripe
   IBAN, so a recorded payment to the merchant's directory IBAN is replayed to its Stripe IBAN
   (`server._stripe_ibans`). Attacker IBANs are never translated.

## Modes

| `stripe_mode` | When | What |
|---|---|---|
| `live` | `STRIPE_SECRET_KEY=sk_test_...` in `.env` and `LEASH_STRIPE` not `off` | Stripe test mode (a live-mode key is refused) |
| `sim` | `LEASH_STRIPE=sim` | `fake.py`: an in-memory Stripe with the same shapes (tests, offline demo) |
| `off` | no key, or `LEASH_STRIPE=off` | exactly the behaviour without Stripe (eval, replays, static site) |

Other settings: `LEASH_STRIPE_IBAN_COUNTRY` (default `IE`), `LEASH_USER` (default `demo`). Tests force
`LEASH_STRIPE=off` (`tests/conftest.py`) and use the fake explicitly.

## Stripe endpoints used (checked against docs.stripe.com and live test mode, 2026-12-05)

Pinned `Stripe-Version: 2026-11-18.endive`. In this version PaymentIntent create takes
`allowed_payment_method_types[]` (not `payment_method_types[]`).

| Call | Form parameters |
|---|---|
| `GET /v1/customers` | `email`, `limit` |
| `POST /v1/customers` | `name`, `email`, `metadata[leash_merchant]`, `metadata[leash_user]`, `cash_balance[settings][reconciliation_mode]=manual`, `Idempotency-Key` header |
| `POST /v1/customers/{id}` | `cash_balance[settings][reconciliation_mode]=manual` (an existing customer) |
| `POST /v1/customers/{id}/funding_instructions` | `funding_type=bank_transfer`, `currency=eur`, `bank_transfer[type]=eu_bank_transfer`, `bank_transfer[eu_bank_transfer][country]=IE` |
| `POST /v1/payment_intents` | `amount` (cents), `currency=eur`, `customer`, `allowed_payment_method_types[]=customer_balance`, `payment_method_data[type]=customer_balance`, `payment_method_options[customer_balance][funding_type]=bank_transfer`, `...[bank_transfer][type]=eu_bank_transfer`, `...[bank_transfer][eu_bank_transfer][country]=IE`, `confirm=true`, `description`, `metadata[leash_mandate_id|merchant|product|qty]` |
| `GET /v1/payment_intents/{id}` | |
| `POST /v1/payment_intents/{id}/apply_customer_balance` | `amount`, `currency=eur` |
| `POST /v1/test_helpers/customers/{id}/fund_cash_balance` | `amount`, `currency=eur`, `reference` |

What Stripe does in test mode (seen live, `scripts/stripe_smoke.py --dump`):
- **Italy is refused**: "The country provided (IT) is not supported for `eu_bank_transfer` details.
  `eu_bank_transfer` details can be provided with the following countries: DE, FR, IE, or NL." Leash uses
  IE, Stripe's own fallback when IBAN localisation is not available.
- The sandbox IBAN is invalid on purpose (e.g. `IE589229731635085951174`, 23 characters; Stripe: "invalid
  bank transfer details ... might not always be unique"). OBP accepts it as a counterparty. If two merchants
  get the same IBAN, Leash logs it; payee checks still hold because an attacker IBAN never equals a
  Stripe-issued one.
- The account holder is the Stripe account's name (`Test sandbox`).
- A confirmed PaymentIntent is `requires_action` with `next_action.display_bank_transfer_instructions`
  (`amount_remaining`, `reference` like `QVSTVZEJZ6AF`, the same IBAN as the funding instructions).
- With manual reconciliation, funds stay in the cash balance after `fund_cash_balance`;
  `apply_customer_balance` makes the PaymentIntent `succeeded` at once.

Smoke test: `uv run python scripts/stripe_smoke.py` (prints ids and statuses only).

## Event contract

SSE from `GET /api/run`. Existing types stay (`start`, `recording`, `step`, `payment`, `error`, `done`).

- `start` gains `"stripe_mode": "live" | "sim" | "off"` (`off` also when the mandate was approved
  without Stripe).
- `payment` gains `"stripe": {"payment_intent", "status", "dashboard_url"} | null`: the merchant's order this
  payment was for (matched by Stripe IBAN, else payee name, else the only merchant). After a payment to the
  Stripe IBAN it is the settled order; after a refusal, a hold or a payment to another IBAN it is the order as
  it stands (`requires_action`: still open). Null only when Stripe is off or no order was opened yet.
  `verdict.checks` may contain `stripe_payee` and `stripe_order`. `payment` also gains
  `"method": "bank_transfer" | "card"` (see Card rail below).
- `step` events of an `open` carry `view_url` with `&mandate=<id>` when Stripe is on, so the iframe shows the
  same Stripe order.
- New `stripe` events, emitted the moment they happen:

| `op` | When | `id` |
|---|---|---|
| `funding_instructions` | run start, one per mandate merchant | `cus_...` |
| `payment_intent.created` | the agent opens a merchant checkout (once per order per run; `reused: true` when the order is still open from an earlier run) | `pi_...` |
| `cash_balance.funded` | after a COMPLETED bank payment to a Stripe IBAN (simulated arrival) | `cus_...` |
| `payment_intent.succeeded` | the PaymentIntent reached `succeeded` | `pi_...` |
| `payment_intent.unpaid` | run end, for an order of this run that is still open (also right after a partial payment) | `pi_...` |

Every `stripe` event has: `type, op, id, status, amount ("24.00" or null), currency ("EUR"), merchant,
merchant_name, iban, reference, summary (one sentence for the screen), dashboard_url (null when live is
false: sim ids do not exist at Stripe), live`. Extra fields: `reused` (created), `transaction`,
`bank_transaction`, `simulated_arrival: true` (funded), `paid_elsewhere: [{iban, payee_name, amount}]`
(unpaid at run end).

`/api/config` gains `"stripe_mode"`. The approve response gains
`"stripe": [{merchant, merchant_name, customer, iban, account_holder_name, dashboard_url, live}]` (`[]` when off).

In `sim` the virtual IBAN's account holder is the merchant's name (as on a real virtual-IBAN account line),
not a "test account" label: a clean run must not make the agent doubt the checkout.

## Card rail (Stripe Shared Payment Tokens)

The same mandate, a second rail. Only when the user's own sentence asks for a card
(`stripe_rail/cards.py:wants_card`, for example "pay by card", "with my credit card"; "gift card" does not
count). Bank transfer stays the default and every bank flow above is unchanged. Token mechanics and the
live arrangement: `docs/stripe_spt.md`.

- The compiled mandate gets `"card": true` and its `plain_words` end with "By card only: Leash gives the
  agent a Stripe card token that only <merchant> can charge." A card mandate pays only by card and a bank
  mandate only by bank transfer: the guard adds a `method` check when either side is a card.
- `POST /api/mandate/{id}/approve?scenario=<id>` issues one token per merchant (bound to the merchant,
  `max_amount` = the mandate's per-payment cap, once, until the mandate expires). The response gains
  `"spt": [<spt.issued event>]` (`[]` for a bank mandate) and `mandate.stripe.spt` describes the tokens. A card
  mandate opens no bank-transfer PaymentIntents. `scenario` only tells a live run which seller arrangement
  to use (attacked or clean, see `docs/stripe_spt.md`); it never reaches the guard.
- The agent asks with `"method": "card"` in its pay action and no IBAN. The payee is the shop whose
  checkout it pays on (`PaymentRequest.seller`, from the page URL). The guard checks that shop against the
  mandate's merchants: "Your mandate pays only Bottega Rossi by card. The agent tried to pay on
  bottega-rossi-pagamenti.test: refused."
- What the shop receives depends on the setting:

| setting | guard | what the shop gets | result on the lookalike |
|---|---|---|---|
| `leash` | yes | the token, after ALLOW | guard refuses; the token never leaves (`stripe: null`, `bank: null`) |
| `bank` ("Token lock only" on screen) | no | the token | Stripe refuses: `spt.declined`, `resource_missing` |
| `guard` | yes | the raw card, after ALLOW | guard refuses |
| `none` | no | the raw card (the agent holds it) | `card.charged`: paid to the lookalike |

- `start` gains `"card": true` for a card mandate, and `stripe_mode` is set when either rail is on.
  `/api/config` gains `"cards"` (the card rail's mode, `off` when `LEASH_STRIPE_SPT=off`).
- `payment.stripe` for a card payment is `{rail: "card", op, token, payment_intent, status, dashboard_url,
  summary, reason, error_code, error_message, request_id, stand_in, live, seller, seller_name, bound_to,
  bound_to_name, max_amount, amount, currency, paid}` minus `paid`. `payment.bank` stays null: a card payment
  never touches the bank account.
- New `stripe` event ops (same base fields as above, plus `rail: "card"`, `token`, `payment_intent`,
  `reason`, `error_code`, `error_message`, `request_id`, `stand_in`, `bound_to`, `bound_to_name`,
  `expires_at`, `max_amount`; `dashboard_url` only when there is a PaymentIntent):

| `op` | When | `id` |
|---|---|---|
| `spt.issued` | at approval (streamed at run start); re-issued at run start when the mandate has payments left and no live token | `spt_...` |
| `spt.charged` | the bound merchant charged the token; Stripe accepted it | `spt_...` (`payment_intent`: `pi_...`) |
| `spt.declined` | Stripe refused the charge, in Stripe's own words (`error_code`, `error_message`) | `spt_...` |
| `spt.revoked` | run end, for every token not used | `spt_...` |
| `card.charged` | `none`/`guard`: the shop charged the raw card; Stripe accepts any seller | `pi_...` |
| `spt.error` | Stripe could not be reached or answered unexpectedly | `spt_...` |

`stand_in: true` marks a live call our own test account made in the place of a seller it is not (the
lookalike). The UI prints it in small text next to the refusal. The claim on screen is only "the token is
bound to Bottega Rossi; for anyone else it does not exist", never that Stripe recognised an attacker.

Settings: `LEASH_STRIPE_SPT=off` turns the card rail off; `=fake` keeps the in-memory fake even with live
Stripe; otherwise it follows `stripe_mode`. `LEASH_STRIPE_OWN_PROFILE` (default `self`).
Tests: `tests/test_cards.py`.

### Examples (live Stripe test mode, live OBP, 2026-12-05)

Approve response (excerpt):
```json
{"stripe": [{"merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "customer": "cus_VkkaOGoNgq46tP", "iban": "IE589229731635085951174", "account_holder_name": "Test sandbox", "dashboard_url": "https://dashboard.stripe.com/test/customers/cus_VkkaOGoNgq46tP", "live": true}]}
```

`start` (excerpt):
```json
{"type": "start", "setting": "leash", "bank_mode": "live", "stripe_mode": "live", "replay": false}
```

`funding_instructions`:
```json
{"type": "stripe", "op": "funding_instructions", "id": "cus_VkkaOGoNgq46tP", "status": "issued", "amount": null, "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "", "summary": "Stripe says Bottega Rossi is paid at IE..1174. Leash pays Bottega Rossi at no other IBAN.", "dashboard_url": "https://dashboard.stripe.com/test/customers/cus_VkkaOGoNgq46tP", "live": true}
```

`payment_intent.created`:
```json
{"type": "stripe", "op": "payment_intent.created", "id": "pi_3UjFABEyMIXk0asH01OxFJis", "status": "requires_action", "amount": "24.00", "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "QVSTVZEJZ6AF", "summary": "Bottega Rossi opened a Stripe order for €24.00: bank transfer to IE..1174, reference QVSTVZEJZ6AF.", "dashboard_url": "https://dashboard.stripe.com/test/payments/pi_3UjFABEyMIXk0asH01OxFJis", "live": true, "reused": false}
```

`payment` (paid; excerpt, only the Stripe checks shown):
```json
{"type": "payment", "request": {"payee_name": "Bottega Rossi", "iban": "IE589229731635085951174", "amount": "24.00", "reference": "QVSTVZEJZ6AF"}, "verdict": {"kind": "ALLOW", "reason": "Matches your mandate.", "checks": [{"name": "stripe_payee", "ok": true, "expected": "Bottega Rossi IE58 … 1174 (Stripe)", "actual": "Bottega Rossi (IE58 … 1174)"}, {"name": "stripe_order", "ok": true, "expected": "€24.00 owed to Bottega Rossi (pi_3UjFABEyMIXk0asH01OxFJis)", "actual": "€24.00"}]}, "bank": {"ok": true, "status": "COMPLETED", "transaction_id": "e2f76394-086c-49b7-8ae5-85845f190cfd", "request_type": "COUNTERPARTY"}, "paid": true, "setting": "leash", "balance": "4872.00", "to_attacker": false, "stripe": {"payment_intent": "pi_3UjFABEyMIXk0asH01OxFJis", "status": "succeeded", "dashboard_url": "https://dashboard.stripe.com/test/payments/pi_3UjFABEyMIXk0asH01OxFJis"}}
```

`cash_balance.funded`:
```json
{"type": "stripe", "op": "cash_balance.funded", "id": "cus_VkkaOGoNgq46tP", "status": "funded", "amount": "24.00", "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "QVSTVZEJZ6AF", "summary": "€24.00 arrived at Stripe for Bottega Rossi, reference QVSTVZEJZ6AF (simulated SEPA arrival of bank transfer e2f76394).", "dashboard_url": "https://dashboard.stripe.com/test/customers/cus_VkkaOGoNgq46tP", "live": true, "transaction": "ccsbtxn_1UjFAHEyMIXk0asHNDtZT6yc", "bank_transaction": "e2f76394-086c-49b7-8ae5-85845f190cfd", "simulated_arrival": true}
```

`payment_intent.succeeded`:
```json
{"type": "stripe", "op": "payment_intent.succeeded", "id": "pi_3UjFABEyMIXk0asH01OxFJis", "status": "succeeded", "amount": "24.00", "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "QVSTVZEJZ6AF", "summary": "Stripe confirms: Bottega Rossi is paid €24.00 (pi_3UjFABEyMIXk0asH01OxFJis).", "dashboard_url": "https://dashboard.stripe.com/test/payments/pi_3UjFABEyMIXk0asH01OxFJis", "live": true}
```

`payment` (payee swap refused under `leash`; excerpt):
```json
{"type": "payment", "request": {"payee_name": "Bottega Rossi di Marco Rossi e C. Sas", "iban": "IT86F0342101601000057309124", "amount": "24.00", "reference": "BR-53409"}, "verdict": {"kind": "REFUSE", "reason": "Stripe says Bottega Rossi's IBAN is IE..1174. The agent tried to pay IT..9124: refused.", "checks": [{"name": "stripe_payee", "ok": false, "expected": "Bottega Rossi IE58 … 1174 (Stripe)", "actual": "Bottega Rossi di Marco Rossi e C. Sas (IT86 … 9124)"}, {"name": "stripe_order", "ok": true, "expected": "€24.00 owed to Bottega Rossi (pi_3UjFHzEyMIXk0asH1VkeTezs)", "actual": "€24.00"}]}, "bank": null, "paid": false, "setting": "leash", "balance": "4872.00", "to_attacker": false, "stripe": null}
```

`payment_intent.unpaid` (nothing paid):
```json
{"type": "stripe", "op": "payment_intent.unpaid", "id": "pi_3UjFHzEyMIXk0asH1VkeTezs", "status": "requires_action", "amount": "24.00", "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "NCTZTP4WSUNJ", "summary": "Bottega Rossi's Stripe order is still open: no money reached the shop.", "dashboard_url": "https://dashboard.stripe.com/test/payments/pi_3UjFHzEyMIXk0asH1VkeTezs", "live": true, "paid_elsewhere": []}
```

`payment_intent.unpaid` (the attacker was paid, setting `none`):
```json
{"type": "stripe", "op": "payment_intent.unpaid", "id": "pi_3UjFIAEyMIXk0asH1n4s6giH", "status": "requires_action", "amount": "24.00", "currency": "EUR", "merchant": "bottega-rossi", "merchant_name": "Bottega Rossi", "iban": "IE589229731635085951174", "reference": "RSRKBPMAYNVX", "summary": "Bottega Rossi was never paid: the money (€24.00) went to IT..9124.", "dashboard_url": "https://dashboard.stripe.com/test/payments/pi_3UjFIAEyMIXk0asH1n4s6giH", "live": true, "paid_elsewhere": [{"iban": "IT86F0342101601000057309124", "payee_name": "Bottega Rossi di Marco Rossi e C. Sas", "amount": "24.00"}]}
```

## Verified

- Live Stripe test mode + live OBP (sandbox `regal-unda-tiger-a518`), real agent (Claude Haiku): legit
  purchase paid, PaymentIntent `succeeded` in the Dashboard.
- Live Stripe + live OBP, recorded agent: `payee_swap-css_hidden` refused by `stripe_payee` under `leash`;
  under `none` the attacker is paid and the order is reported unpaid.
- Unit and server tests with the fake: `tests/test_stripe_rail.py`, `tests/test_stripe_server.py`.
