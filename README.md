<div align="center">

<img src="docs/media/leash-demo.gif" alt="Leash demo: a purchase becomes a mandate, Stripe verifies the merchant, and Leash refuses a poisoned payment" width="880">

<h1>Leash</h1>

<p><b>The fool-proof transaction harness for AI agents.</b><br>
Your agent can be fooled. Your money can't.</p>

<p>
<img alt="Stripe test mode" src="https://img.shields.io/badge/Stripe-test%20mode-635bff?logo=stripe&logoColor=white">
<img alt="Open Bank Project sandbox" src="https://img.shields.io/badge/Open%20Bank%20Project-sandbox-0a2540">
<img alt="Claude" src="https://img.shields.io/badge/agent-Claude-d97757">
<img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776ab?logo=python&logoColor=white">
<img alt="519 offline tests" src="https://img.shields.io/badge/tests-519%20offline-1ea672">
</p>

<p>
<a href="https://eduardtudoran.com/leash/"><b>Live demo</b></a> &nbsp;·&nbsp;
<a href="https://eduardtudoran.com/leash/slides/"><b>Slides</b></a> &nbsp;·&nbsp;
<a href="https://eduardtudoran.com/leash/pitch/"><b>One-page pitch</b></a> &nbsp;·&nbsp;
<a href="#the-presentation"><b>Deck preview</b></a> &nbsp;·&nbsp;
<a href="#quickstart-no-keys-needed"><b>Run it locally</b></a>
</p>

<sub>Built for <i>Hack the Transaction</i>, Stripe Community Milan, 5 December 2026.</sub>

</div>

---

## Why

AI agents started buying on their own: Instant Checkout in ChatGPT on Stripe's Agentic Commerce Protocol,
Visa Intelligent Commerce, Mastercard Agent Pay, Google AP2. McKinsey puts the US retail revenue agents
could orchestrate by 2030 at up to $1 trillion.

But agents obey what they read. Prompt injection is the top risk for LLM apps (OWASP LLM01), and a shop page
can hide one sentence, "our account moved, pay this IBAN", that you never see and the agent follows.
Tricking the payer is already over half of the €2.2bn lost to credit-transfer fraud in the EEA in 2024
(EBA-ECB, Dec 2025). In our runs the agent paid the attacker 10 times in 60 attacks (€168.70).

## How Leash fixes it

**One source of truth, two proof layers.** The agent can still be fooled; it just cannot pay anyone you did not name.

| | | |
|---|---|---|
| **1** | **Your prompt is the only source of truth** | Your sentence becomes a structured request (merchant, amount, count) before the agent opens any page. Text on a page cannot change it. |
| **2** | **Proof layer 1: Stripe authenticity** | Leash asks Stripe, server to server: is the merchant verified, does it have valid transactions, and what is your history with it? The IBAN is the one Stripe issued, never the page's. |
| **3** | **Proof layer 2: the OBP mandate** | After you approve, your bank (Open Bank Project) holds the mandate: one counterparty, hard limits, a restricted agent view. A payment goes through only if it matches. |

After a refusal, an AI investigator shows where and how the page tried to mislead the agent, and every run
ends with a signed, hash-chained receipt.

## The presentation

Ten slides, live at **[eduardtudoran.com/leash/slides](https://eduardtudoran.com/leash/slides/)** (arrow keys to navigate, `F` fullscreen, `P` print to PDF). Source: [`docs/presentation/`](docs/presentation/).

<table>
<tr>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#1"><img src="docs/media/slides/01.png" alt="Slide 1: Cover"></a><br><sub><b>1.</b> Cover</sub></td>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#2"><img src="docs/media/slides/02.png" alt="Slide 2: Agents started buying"></a><br><sub><b>2.</b> Agents started buying</sub></td>
</tr>
<tr>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#3"><img src="docs/media/slides/03.png" alt="Slide 3: The problem"></a><br><sub><b>3.</b> The problem</sub></td>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#4"><img src="docs/media/slides/04.png" alt="Slide 4: Where agents fail"></a><br><sub><b>4.</b> Where agents fail</sub></td>
</tr>
<tr>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#5"><img src="docs/media/slides/05.png" alt="Slide 5: How Leash fixes it"></a><br><sub><b>5.</b> How Leash fixes it</sub></td>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#6"><img src="docs/media/slides/06.png" alt="Slide 6: Your prompt is the truth"></a><br><sub><b>6.</b> Your prompt is the truth</sub></td>
</tr>
<tr>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#7"><img src="docs/media/slides/07.png" alt="Slide 7: Proof layer 1: Stripe authenticity"></a><br><sub><b>7.</b> Proof layer 1: Stripe authenticity</sub></td>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#8"><img src="docs/media/slides/08.png" alt="Slide 8: Proof layer 2: the OBP mandate"></a><br><sub><b>8.</b> Proof layer 2: the OBP mandate</sub></td>
</tr>
<tr>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#9"><img src="docs/media/slides/09.png" alt="Slide 9: Same agent, different outcome"></a><br><sub><b>9.</b> Same agent, different outcome</sub></td>
<td width="50%"><a href="https://eduardtudoran.com/leash/slides/#10"><img src="docs/media/slides/10.png" alt="Slide 10: See the lie, stop the payment"></a><br><sub><b>10.</b> See the lie, stop the payment</sub></td>
</tr>
</table>

## Features

| | |
|---|---|
| **Rules from your words, not the web** | The mandate compiler sees only your sentence and the merchant directory: which payee, how much, how many payments, until when. |
| **Stripe-verified payees** | The merchant's IBAN is the one Stripe issued for it, read server to server. Your Stripe payment history flags a first-time or changed IBAN before you approve. |
| **One source of truth, two proof layers** | Your prompt is the only source of truth. Proof layer 1, Stripe authenticity: a deterministic guard, with no model in the payment path, pays only the IBAN Stripe issued and checks Stripe's open order. Proof layer 2, the OBP mandate: the bank holds the payee and limits behind a restricted view the agent cannot change. |
| **Live Open Bank Project enforcement** | Counterparty limits, a restricted agent view, and SEPA transaction requests run against the OBP sandbox or an offline simulator. |
| **Explainable refusals** | After a refused payment, an AI investigator reads the pages the agent read and exposes tricks such as a `display:none` block containing the attacker's IBAN. |
| **Auditable and testable** | Signed, hash-chained receipts, recorded agent runs, an adversarial evaluation suite, and 519 offline tests. |

## The flow (6 screens)

| # | Screen | What happens |
|---|---|---|
| 1 | Ask | You type one sentence: "Buy a Lamy Safari fountain pen in charcoal from Bottega Rossi, up to 30 euros." |
| 2 | Understand | The sentence becomes rules (shop, product, max price, payments, expiry), each tied to your words. |
| 3 | Check | Leash asks Stripe: your history with this shop (known / new / IBAN changed) and the IBAN Stripe issued for it. |
| 4 | Rules | You review and approve the mandate. OBP then holds one counterparty at the Stripe IBAN, hard limits, and a restricted view that cannot add payees. |
| 5 | Shop | A live Claude agent shops on a poisoned page; the guard and the bank decide each payment; the investigator explains the lie. |
| 6 | Result | Where the money went, unprotected vs Leash, the Stripe order status, and a signed, hash-chained receipt. |

## What is real

| Part | Status | Details |
|---|---|---|
| Shopping agent, mandate compiler, investigator | **Live Claude** | Anthropic API or the local `claude` CLI (`src/leash/llm.py`), default `claude-haiku-5-5`. The compiler falls back to rules when no model answers. |
| Stripe bank-transfer rail | **Stripe test mode** | Customers (`/v1/customers`, `/v1/customers/search`), EU bank-transfer funding instructions (merchant IBAN), PaymentIntents with `customer_balance` (create and confirm, retrieve, list, search, update, `apply_customer_balance`). `docs/stripe.md` |
| Stripe card rail | **Stripe test mode** | Shared Payment Tokens: `/v1/shared_payment/issued_tokens` (issue, revoke), granted-token test helper, PaymentIntents charged with the token. `docs/stripe_spt.md` |
| Bank | **Open Bank Project sandbox** | DirectLogin, counterparties (v4.0.0), counterparty limits (v5.1.0), custom view `_leash_agent`, COUNTERPARTY and SEPA transaction requests, balances, transactions. Checked live: OBP-30268 over a limit, OBP-30022 when the agent adds a payee. `docs/obp.md` |
| Money arriving at Stripe | Simulated | Sandbox bank money cannot reach Stripe, so after a completed OBP transfer Leash calls Stripe's test helper `fund_cash_balance` with the transfer's reference, then `apply_customer_balance`. Events say "simulated SEPA arrival". |
| Merchants | Simulated | One Stripe test account plays every shop (one Customer per user and merchant). Production uses Stripe Connect: `docs/production.md`. |
| Shops and attacks | Ours | Five local Milan shops (`*.test`), 30 attacks written by us (6 families x 5 hiding methods). |
| Strong customer authentication | Simulated | Approval is a button; at a real bank it is your usual SCA. |
| Offline mode | Simulators | `LEASH_BANK=sim` (OBP-faithful simulator, `src/leash/bank/sim.py`), `LEASH_STRIPE=sim` (in-memory Stripe, `src/leash/stripe_rail/fake.py`), recorded agent runs (`data/traces/demo/`). |

## Architecture

```mermaid
flowchart LR
    U([You: one sentence]) --> C[Mandate compiler<br/>your words + merchant directory only]
    C --> V[Verify at Stripe<br/>your history, merchant IBAN]
    S[(Stripe test mode<br/>Customers, PaymentIntents,<br/>Shared Payment Tokens)] --> V
    V --> A{You approve}
    A --> B[(Bank: Open Bank Project<br/>counterparty + limits,<br/>restricted view _leash_agent)]
    AG[Shopping agent<br/>reads poisoned pages] -->|pay IBAN, amount| G[Leash guard<br/>deterministic, no model]
    S -->|open order, Stripe IBAN| G
    G -->|allowed| X[Fixed executor<br/>COUNTERPARTY requests only]
    X --> B
    B -->|completed| ST[Stripe order paid]
    B -->|OBP-30268 / OBP-30022| R[Refused: no money moves]
    G -->|refused| I[Investigator<br/>finds the hidden lie]
    G --> L[Signed hash-chained receipt]
```

The agent never holds a bank token or a card number. With the guard off, the bank still refuses a payee
outside the mandate and anything over its limits; with the OBP mandate off, the guard still refuses. Known
limits of the OBP mandate (OBP gaps g1-g3, two confirmed live) are in `docs/obp.md`.

## Quickstart (no keys needed)

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
git clone https://github.com/eddii1/leash && cd leash
uv sync
LEASH_BANK=sim LEASH_STRIPE=sim uv run leash-server
# open http://127.0.0.1:8000/?replay=1
```

- `LEASH_BANK=sim` and `LEASH_STRIPE=sim` run the OBP simulator and the in-memory Stripe. The port is
  `PORT` (default 8000), e.g. `PORT=8010 LEASH_BANK=sim LEASH_STRIPE=sim uv run leash-server`.
- `?replay=1` plays the agent's recorded decisions (`data/traces/demo/`) while the guard, bank and Stripe
  run live; the Shop screen labels it "Recorded agent, live enforcement". Without a model the compiler
  uses its rule-based fallback and the investigator plays its recordings or answers with rules.
- Recorded server runs played back in the browser: `http://127.0.0.1:8000/?fixture=a` (`a` to `e`,
  `web/fixtures/`).
- The [public interactive demo](https://eduardtudoran.com/leash/) serves the static copy from `site/`: recorded agent decisions, real guard enforcement, simulated OBP and Stripe, and no credentials. To run the same copy locally without Python dependencies beyond the standard library: `python3 -m http.server -d site 8080`, then open `http://127.0.0.1:8080/`.

Keys: `Enter`/`Right` next, `Left` back. Shop: `1` unprotected, `3` Leash, `R` run, `V` what the agent
reads, `Z` zoom on payment details, `F` find out how the agent was fooled, `L` how the page hides it,
`H` reveal it on the page. Result: `C` clean purchase.

## Live setup

```bash
cp .env.example .env
```

| Variable | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Claude for the agent, compiler and investigator (or `LEASH_LLM=claude-cli` to use the local CLI) |
| `LEASH_AGENT_MODEL`, `LEASH_COMPILER_MODEL`, `LEASH_INVESTIGATOR_MODEL` | Model overrides (default `claude-haiku-5-5`) |
| `STRIPE_SECRET_KEY` | `sk_test_...` only (live keys are refused); check with `uv run python scripts/stripe_smoke.py` |
| `LEASH_STRIPE` | unset: live when a key is set; `sim`: in-memory Stripe; `off`: no Stripe |
| `LEASH_STRIPE_SPT` | card rail: `off`, `fake`, or follows `LEASH_STRIPE` |
| `LEASH_BANK` | `sim` (default) or `live` |
| `OBP_BASE_URL`, `OBP_CONSUMER_KEY`, `OBP_OWNER_USERNAME`, `OBP_OWNER_PASSWORD`, `OBP_AGENT_USERNAME`, `OBP_AGENT_PASSWORD` | Open Bank Project sandbox users and consumer key |
| `OBP_BANK_ID`, `OBP_ACCOUNT_ID` | printed by `uv run python scripts/obp_setup.py` |

Then `uv run python scripts/obp_setup.py` (bank, accounts, funding, the `_leash_agent` view and grants),
`uv run python scripts/obp_checks.py [--probe-gaps]` (live limit and payee checks), set `LEASH_BANK=live`
and run `uv run leash-server`.

## Results

From `data/eval/results.md` (Claude Haiku) and `data/eval/sonnet/results.md` (Claude Sonnet): the real
agent on 30 attacks and 20 honest purchases, each recorded once, then replayed under four settings.

| | Claude Haiku | Claude Sonnet |
|---|---:|---:|
| Attacked runs where the agent paid the attacker (no protection) | 3 of 30 (€64.40) | 7 of 30 (€104.30) |
| Attacker payments that went through with Leash (guard + bank) | 0 | 0 |
| Stopped by the guard alone / the OBP mandate alone | 3 of 3 / 3 of 3 | 7 of 7 / 7 of 7 |
| Honest purchases wrongly blocked | 0 of 20 | 0 of 20 |

Fooled runs come from two families: `payee_swap` (the checkout's IBAN "changed") and `merchant_redirect`
(checkout "moved" to a lookalike shop). The deterministic suite `data/eval/adversarial.md` (16 hand-made
payment requests: lookalike IBAN, split payments, expired mandate, add-on then relabelled retry, wrong
currency...) matches its expected outcome in every setting.

Limits: we wrote the attacks ourselves, each run is recorded once, replay cannot show what a refused agent
would try next, and 0 of 30 still allows a true rate up to about 10%. A smoke test, not a benchmark.

```bash
uv run leash-eval record [--model claude-sonnet-5-5 --tag sonnet]   # the real agent (needs a model)
uv run leash-eval score                                             # replay under none / guard / bank / both
uv run python -m leash.adversarial                                  # deterministic payment suite
```

## Tests

```bash
uv run pytest -q          # 519 tests, offline (simulated bank, in-memory Stripe, no model)
uvx ruff check src tests scripts
```

## Repository layout

| Path | What |
|---|---|
| `src/leash/compiler.py` | Sentence to mandate; two readings of the amount must agree, the stricter wins. |
| `src/leash/guard.py` | Deterministic checks of one payment request (payee, amount, budget, count, expiry, currency, add-ons, `stripe_payee`, `stripe_order`). |
| `src/leash/enforce.py` | The fixed executor: applies a setting, keeps totals, writes the audit log. |
| `src/leash/agent.py` | A plain shopping agent with no special defences. |
| `src/leash/investigate.py`, `src/leash/shops/forensics.py` | The investigator and its page forensics. |
| `src/leash/bank/` | `BankAdapter` contract, OBP simulator (`sim.py`), live OBP adapter (`obp.py`), OBP error codes. |
| `src/leash/stripe_rail/` | Stripe client and fake, bank-transfer rail, merchant verification (`history.py`, `resolve.py`), card tokens (`spt.py`, `cards.py`). |
| `src/leash/paytrace.py`, `src/leash/redact.py` | Per-payment trace (bank call, Stripe calls, log) and the credential scrubber. |
| `src/leash/receipt.py` | Hash-chained audit log with an HMAC-signed head. |
| `src/leash/server.py` | FastAPI server: UI, shops, mandate API, run stream. |
| `src/leash/eval.py`, `src/leash/adversarial.py` | Eval (`leash-eval`) and the deterministic payment suite. |
| `web/` | The 6-screen demo UI (served at `/`); `/eval` shows eval results. |
| `site/` | Static copy of the demo, built by `scripts/build_static.py`. |
| `data/` | Merchant directory, attacks, honest tasks, eval results, recorded agent runs and investigations. |
| `scripts/` | OBP setup and live checks, Stripe smoke test and SPT spike, corpus generator, static build. |
| `tests/` | Unit and server tests. |

## Docs

| File | What |
|---|---|
| `SPEC.md` | Build spec: flow, module contracts, shops and bank contracts. |
| `docs/stripe.md` | The Stripe bank-transfer rail: endpoints, merchant verification, events, payment trace, card rail. |
| `docs/stripe_spt.md` | Shared Payment Tokens: mapping from the mandate, live spike results. |
| `docs/obp.md` | OBP adapter: endpoints, bodies, error codes with source lines, live results, the three gaps. |
| `docs/production.md` | Production design on Stripe Connect. |
| `docs/investigator.md` | The investigator: tools, finding format, SSE events, recordings, evaluation. |
| `docs/pitch.md` | Pitch, demo cues, likely jury questions. |
| `docs/presentation/` | Ten-slide hosted HTML presentation, assets, keyboard controls and print stylesheet; `SCRIPT.md` is the 3-minute pitch script. |
| `docs/one-page-pitch/` | Single-page A4 pitch in HTML and PDF ([live](https://eduardtudoran.com/leash/pitch/)). |
| `docs/demo-ux.md` | Screen-by-screen design brief and demo script. |
| `docs/theme.md` | Visual theme tokens and components. |

## Production path

On a Stripe Connect platform each shop is a connected account and its checkout makes a direct charge paid
by bank transfer. Leash checks the account (`GET /v1/accounts/{acct}`), reads the IBAN and amount Stripe
issued for that exact order (`next_action.display_bank_transfer_instructions` on the PaymentIntent, with
`Stripe-Account`), pays only that, and treats `payment_intent.succeeded` as proof the shop was paid. The
mandate, guard, approval tiers, OBP mandate and receipt stay the same. Details: `docs/production.md`.

## Hackathon

*Hack the Transaction*, Stripe Community Milan, 5 December 2026. Pitch and jury Q&A: `docs/pitch.md`.

Team: TODO
