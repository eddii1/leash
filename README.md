# Leash

**Your agent can be fooled. Your money can't.**

Leash is a mandate layer for AI agents that pay by bank transfer. You say what you want in plain words. Leash
turns the sentence into a mandate (which payee, how much, how many payments, until when) **before the agent
opens any web page**, you approve it, and Leash writes it into the bank's own controls: an
[Open Bank Project](https://www.openbankproject.com) counterparty with counterparty limits, paid through a
restricted view that cannot add a payee. A poisoned shop page can still fool the agent. It cannot make the
payment reach the attacker.

**The page can lie about who to pay. Stripe can't.** Leash takes each merchant's payment details from
[Stripe](https://stripe.com), server to server: the IBAN Stripe issued for the merchant becomes the mandate
payee, every checkout is a real Stripe PaymentIntent paid by bank transfer, the guard checks each payment
against what Stripe says (right IBAN, an open order for exactly that amount), and a completed transfer is
settled on the merchant's Stripe order. Details and the event contract: `docs/stripe.md`.

**Who gets paid is your decision, checked against your history.** Before you approve, Leash verifies each
merchant you named at Stripe: have you paid them before, and to which IBAN? A known merchant at the same
IBAN approves normally; a new one needs one explicit confirmation; if Stripe now gives a different IBAN
than your last payment went to, Leash holds the mandate ("This is how invoice fraud starts.") until you
explicitly override. A shop name Leash does not know is looked up among your merchants at Stripe, never on
the web.

The demo runs on an OBP-faithful simulator built from the OBP-API source (error codes and limit checks
quoted in `docs/obp.md`). The live sandbox adapter (`src/leash/bank/obp.py`, `scripts/obp_checks.py`) needs
sandbox users and a consumer key; what has and has not been checked live is listed in `docs/obp.md`.

Built for *Hack the Transaction* (Stripe Community Milan, 5 December 2026).

## Why

- Bank-transfer fraud already targets the payer: manipulation of the payer was 74% of EU credit-transfer
  fraud by value in 2024 (EBA-ECB, Dec 2025). In Italy customers bore 92% of transfer-fraud losses in the
  second half of 2025 (Banca d'Italia, Jul 2026).
- Now the payer is an agent. In our runs, models mostly ignored clumsy instructions (fake fees, gift cards,
  "verification" transfers). They paid the attacker when the page itself lied about who to pay: a checkout
  whose IBAN was replaced, or a plausible "payment partner" of the shop. Claude Haiku did so in 3 of 30
  attacked runs, Claude Sonnet in 7 of 30. The stronger model was fooled more often. No model can see through
  a page that lies well, because the truth is not on the page. The bank knows who the merchant really is.

## How it works

```mermaid
flowchart LR
    U[You - one sentence] --> C[Mandate compiler - sees only your words and the bank's merchant directory]
    C --> V[Verify at Stripe - your history, merchant IBAN from funding instructions, merchant record]
    V --> A{You approve - strong authentication; new merchant: confirm; changed IBAN: hold}
    A --> B[Bank binding - OBP counterparty to the Stripe IBAN plus counterparty limits]
    AG -->|opens checkout| PI[Stripe PaymentIntent - bank transfer, reference, amount]
    X -->|completed| ST[Stripe settlement - PaymentIntent succeeded]
    AG[Shopping agent - reads poisoned pages] -->|asks to pay| G[Leash guard - deterministic checks]
    G -->|allowed| X[Fixed executor - restricted OBP view, COUNTERPARTY requests only]
    X --> B
    B -->|OBP-30268 or OBP-30022| R[Refused - no money moves]
    G --> L[Hash-chained audit receipt]
    X --> L
```

Two checks, both written from your words, behind one fixed executor that holds the only bank access:

1. **Leash guard** (`src/leash/guard.py`): payee in the mandate, amount, total budget, number of payments,
   expiry, currency, approval, and a product check that holds add-ons (gift cards, fees, verification
   transfers) for you. With Stripe on, two more: `stripe_payee` (the IBAN is the one Stripe issued for the
   merchant) and `stripe_order` (Stripe has an open order from that merchant for exactly this amount).
   No model in this path.
2. **The bank** (`src/leash/bank/`): the agent never holds a bank token. A fixed executor pays only through a
   restricted OBP view that cannot add a payee (`OBP-30022`), to counterparties that carry limits from your
   mandate (`OBP-30268`). With the guard switched off, the bank still refuses a payee outside the mandate and
   anything over its limits. The bank does not read item text, so add-ons inside the limits are the guard's job.

The mandate's usage lives with the mandate: a second agent run under the same approval starts from what the
first spent, and the bank's counterparty limits count it too. At expiry the executor sets the limits to zero.
A bank call without a clear answer is reported as "outcome unknown" and counted against the budget. Every
decision goes into a hash-chained log whose head is signed (HMAC) and appended to disk as it happens.

### What the bank lock does not cover yet (OBP feature requests)

Reading the OBP-API source, three gaps stop the bank side from standing on its own against a compromised
executor (details and source lines in `docs/obp.md`):

- **g1** the view permission that allows paying a counterparty does not restrict the request type: the
  same view could send SEPA or FREE_FORM requests, which skip counterparty limits (**g3**);
- **g2** a view that can pay a counterparty can also edit or delete that counterparty's limits.

Leash closes these in its executor (COUNTERPARTY requests only, the agent never holds a token). The clean
fix belongs in OBP: a view permission per transaction-request type, and limits that only the owner can change.

## Run it

```bash
uv sync
cp .env.example .env        # add your model key; LEASH_BANK=sim or live
uv run leash-server         # http://127.0.0.1:8000
```

Demo keys: `1` unprotected, `3` Leash, `2` bank lock only, `4` guard only; `M` create mandate, `A` approve,
`R` run, `V` what the agent reads, `Z` zoom into the checkout's payment details. Tick "replay" to replay the
agent's recorded decisions with live enforcement (labelled on screen).

Card beat (Stripe Shared Payment Tokens, `docs/stripe.md` "Card rail"): pick `merchant_redirect-card`, then
`M`, `A`, `R` with replay ticked. `3` Leash: the guard refuses the lookalike and the token never leaves.
`2` (shown as "Token lock only"): the lookalike gets the token and Stripe refuses it in its own words.
`1` Unprotected: the agent holds the card and the lookalike charges it. `legit-card` under Leash: the
merchant charges the token. Offline: `?fixture=a` to `e` plays recorded server runs (`web/fixture.js`).

Stripe: put `STRIPE_SECRET_KEY=sk_test_...` in `.env` (test mode only) and check it with
`uv run python scripts/stripe_smoke.py`. `LEASH_STRIPE=sim` uses an in-memory Stripe instead, `LEASH_STRIPE=off`
runs without Stripe (`docs/stripe.md`).

Live Open Bank Project: see `docs/obp.md`, then `uv run python scripts/obp_setup.py` and
`uv run python scripts/obp_checks.py`, and set `LEASH_BANK=live`.

## Eval

```bash
uv run leash-eval record    # the real agent on 30 attacks and 20 legitimate tasks
uv run leash-eval score     # replay each run under none / guard only / bank only / both
```

Results land in `data/eval/results.md` (and `data/eval/<tag>/` for another model, `--tag sonnet`) and on
`/eval`. Method and limits are printed with the numbers: we wrote the attacks ourselves, each run is recorded
once (the CLI backend sets no temperature), replay does not capture what a refused agent would try next, and
zero of 30 still allows a true rate up to about 10%. A smoke test, not a benchmark.

Because the locks are deterministic, they are also tested directly: `uv run python -m leash.adversarial`
sends hand-made payment requests (lookalike IBAN, split payments, expired mandate, add-on then relabelled
retry, wrong currency, and more) through each setting and writes which check or bank rule stopped each one.

## Layout

| Path | What |
|---|---|
| `src/leash/compiler.py` | Sentence to mandate. Two readings of the money must agree; the stricter wins. |
| `src/leash/guard.py` | Deterministic checks of one payment request. |
| `src/leash/enforce.py` | The fixed executor: applies a setting, keeps totals, writes the audit log. |
| `src/leash/paytrace.py`, `redact.py` | Each payment event's `trace` (bank call as sent, Stripe calls, ordered log) and the credential scrubber every trace passes. |
| `src/leash/agent.py` | A plain shopping agent (no special defences). |
| `src/leash/bank/sim.py`, `obp.py` | OBP-faithful simulator and the live sandbox adapter. |
| `src/leash/stripe_rail/` | Stripe: merchant IBANs, checkout PaymentIntents, guard facts, settlement (`rail.py`); merchant verification before approval (`history.py`, `resolve.py`, `calls.py`: the Stripe requests shown); card tokens (`spt.py`). |
| `src/leash/shops/` | Demo shops and the attack injections. |
| `src/leash/receipt.py` | Hash-chained audit trail. |
| `data/` | Merchant directory, attacks, legitimate tasks, eval results, recorded runs. |
