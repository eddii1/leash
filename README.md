# Leash

**Your agent can be fooled. Your money can't.**

Leash is a mandate layer for AI agents that pay. Your words become a fixed set of payment rules before the agent opens any page: the merchant is confirmed at Stripe and against your own payment history, you approve, and your bank (Open Bank Project) enforces the rules. When a poisoned checkout page tricks the agent into paying someone else, Leash and the bank refuse the payment. A clean purchase is paid and the Stripe order is marked paid.

Built for Hack the Transaction (Stripe Community Milan, 5 December 2026).

## Source code

The source lives in the `leash-core` submodule, which is private until after judging. Judges and organisers can ask for access.

```
git clone --recurse-submodules https://github.com/eddii1/leash.git
```

## How it works

1. **Ask**: you tell the agent what to buy, for example "a charcoal Lamy Safari from Bottega Rossi, up to 30 euros".
2. **Understand**: Leash extracts the merchant, product, price cap, number of payments and expiry from your words only.
3. **Check**: your history with this merchant first (first time, paid before, or IBAN changed), then the merchant's IBAN as Stripe knows it.
4. **Approve**: you approve the merchant and the limits.
5. **Rules**: the rules are bound at your bank: the only allowed payee, the limits, and an agent access that cannot add a payee.
6. **Shop**: the agent browses and pays; a page that lies is caught at the payment step, field by field.
7. **Result**: where the money went, with a signed receipt.

Stack: Python (FastAPI), Claude agents, Stripe test mode (bank transfers via customer balance, Shared Payment Tokens), Open Bank Project sandbox.
