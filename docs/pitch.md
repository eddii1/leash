# Leash: the pitch

Hack the Transaction, Stripe Community Milan, 5 Dec 2026. The demo is the pitch; under a minute of talk around it.

## 1. Opening (30 s)

> AI agents are starting to pay for us. This is for anyone who lets an agent shop with their money, and for the
> banks that carry the loss. The problem: a shop page can hide one sentence, "our bank account changed", and your
> agent sends your money to a scammer. We tested it: Claude Sonnet fell for it 7 times in 30. Leash makes sure
> even a fooled agent can only pay who you chose.

## 2. Demo cues

| # | Screen | Say |
|---|---|---|
| 1 | Ask | "I tell my agent what to buy, like I'd tell a friend." |
| 2 | Understand | "Before any page opens, my words become rules, each linked to what I said." |
| 3 | Check | "First my own history, then Stripe: the same bank account I always paid." |
| 4 | Approve | "I approve once. A new shop needs an extra yes; a changed account is blocked." |
| 5 | Rules | "My bank now holds the rules: one payee, 30 euros, no new payees." |
| 6a | Shop | "A live Claude agent shops. This checkout page hides a lie." |
| 6b | Stopped | **WOW 1** "Fooled. It asks to pay a stranger's IBAN. Leash stops it." |
| 6c | Investigate | **WOW 2** "Another AI searches the page alone... display: none. Invisible to me, read by my agent." |
| 7 | Result | **WOW 3** "Without Leash: scammer 24 euros, shop never paid. With Leash: zero." |
| 7 | Clean | "An honest purchase: Stripe order created, funded, paid. Safe, and still usable." |

## 3. Close (20 s)

> Payers used to be people; now they are software that believes what it reads. Banks and payment providers pay
> for Leash: since October 2025 they must verify the payee on every euro transfer, and scam losses are moving onto
> them. Agent platforms pay so their agents can be trusted with money.
> **Your agent can be fooled. Your money can't.**

## 4. How this fits the hackathon

| Criterion / tip | Evidence |
|---|---|
| Completion | Live end to end: Claude agent, Stripe test mode, OBP sandbox. 519 tests, offline replay fallback. |
| Business viability | Buyers with a reason: banks and PSPs (payee checks, scam liability), agent platforms. Existing rails. |
| Challenges | Payer manipulation is 74% of EU transfer fraud by value (EBA-ECB, 2024). Now the payer is an agent. |
| Usage of tech | Stripe IBANs, PaymentIntents, Shared Payment Tokens; OBP counterparty limits, restricted view; Claude. |
| Technical excellence | No AI in the payment decision; two independent locks; signed audit chain; two OBP gaps found live. |
| Make Stripe central | You pay EUR 24 for a pen to the IBAN Stripe issued; the order goes Created, Funded, Paid. Card variant on Shared Payment Tokens. |
| Make something beautiful | Stripe-styled UI, one idea per screen, step bar, big verdicts. |
| Clear pitch | Who, problem, working demo, why it matters; no jargon spoken. |

## 5. Likely jury questions

1. **Why not a smarter model?** Sonnet was fooled more than Haiku (7 vs 3 of 30). The truth is not on the page, so Leash decides with fixed checks, no AI.
2. **Is the Stripe flow real?** Test mode: IBAN from customer funding instructions, real PaymentIntents, settled via apply_customer_balance. The SEPA arrival uses Stripe's test helper, since sandbox bank money cannot reach Stripe.
3. **How does it work in production?** On a Stripe Connect platform each shop is a connected account. Leash checks the shop is verified (`GET /v1/accounts/{acct}`), then reads the IBAN Stripe issued for this exact order (`GET /v1/payment_intents/{pi}` with `Stripe-Account`, `next_action.display_bank_transfer_instructions`), and pays only that IBAN, the exact amount owed. `payment_intent.succeeded` proves the shop was paid. Details: docs/production.md; press P on the Check screen.
4. **Is the bank real?** OBP sandbox, checked live today: EUR 70 over a 60 cap refused (OBP-30268); the agent adding a payee refused (OBP-30022).
5. **What if the shop really changed bank?** Leash holds it until you override twice, after checking with the shop.
6. **Does it block honest purchases?** 0 of 40 in our eval (20 per model). We wrote the attacks ourselves: a smoke test, not a benchmark.
7. **Different from Stripe's agent tokens or Visa?** Those bind card tokens to a seller; we use Stripe's for cards. Leash brings that to bank transfers, with rules from your words.

**Sources and open points:** the payee check "since October 2025" is EU Verification of Payee, Regulation (EU)
2024/886, mandatory since 9 October 2025 (`docs/production.md`). The scam-liability shift (PSR) comes from the
hackathon notes, not the repo, and sources disagree: say "moving onto them", not a date. No pricing is defined;
if asked: a fee per protected account, to be validated.

