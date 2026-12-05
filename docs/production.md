# Leash in production: Stripe Connect

Production design, not run in this demo. Requests checked against docs.stripe.com on 2026-12-05.

## Who runs it

A Stripe Connect platform (agent-commerce platform, marketplace, bank or PSP partner) runs Leash. Each shop
is a connected account whose checkout makes a **direct charge**: a PaymentIntent paid by bank transfer
(`customer_balance`, `eu_bank_transfer`). Leash reads Stripe with the platform key plus `Stripe-Account:
acct_...`, never from the page. The user's bank (OBP in the demo) holds the mandate as a limited counterparty.

```mermaid
sequenceDiagram
    participant U as User
    participant L as Leash
    participant A as Agent
    participant P as Stripe Connect platform
    participant M as Merchant connected account
    participant B as User's bank (open banking / OBP)
    U->>L: "a pen from Bottega Rossi, max 24 euros"
    L->>P: GET /v1/accounts/acct_...
    L->>M: GET /v1/payment_intents?customer= (Stripe-Account)
    L-->>U: known / new / IBAN changed
    U->>L: approve (strong authentication)
    L->>B: counterparty + limits from the mandate
    A->>M: shop checkout creates PaymentIntent (direct charge)
    A->>L: pay IBAN X, 24.00 EUR
    L->>M: GET /v1/payment_intents/pi_... (Stripe-Account)
    M-->>L: next_action.display_bank_transfer_instructions
    L->>B: SEPA transfer through the restricted view
    B->>M: transfer to the virtual IBAN
    P-->>L: webhook payment_intent.succeeded (account = acct_...)
```

## Checks

| Check | Stripe request | Field compared | What it stops |
|---|---|---|---|
| Merchant can take payments | `GET /v1/accounts/{acct}` | `charges_enabled`, `requirements.disabled_reason`, `requirements.past_due`, `capabilities.sepa_bank_transfer_payments` | paying an unverified, paused or rejected account (`rejected.fraud`) |
| Name matches your words | same | `business_profile.name`, `url`, `country`, `created` vs the shop you named | lookalike or brand-new shops |
| Order is from that merchant | `GET /v1/payment_intents/{pi}` with `Stripe-Account` | found on the mandate's account (else 404), `customer`, `status` = `requires_action` | an order from another account, a paid or cancelled order |
| Payee IBAN | same | `next_action.display_bank_transfer_instructions.financial_addresses[].iban.iban` | a swapped IBAN on the page |
| Exact amount | same | `...display_bank_transfer_instructions.amount_remaining`, `currency` | fake fees, gift cards, inflated totals |
| Reference | same | `...display_bank_transfer_instructions.reference` sent as the transfer remittance | unmatched payments |
| Beneficiary name | same | `...iban.account_holder_name` vs `business_profile.name`, then EU Verification of Payee at the bank | a name mismatch |
| Your history | `GET /v1/payment_intents?customer=cus_...` with `Stripe-Account` | succeeded orders and the IBAN Leash recorded for each | first-time payee, IBAN changed since last time |
| Really paid | Connect webhook `payment_intent.succeeded` | top-level `account`, `data.object.id`, `amount_received` | "paid" claims without money at the merchant |

Cards: Shared Payment Tokens (`POST /v1/shared_payment/issued_tokens`, `seller_details[network_business_profile]`,
`usage_limits[...]`): only the bound seller can charge, once, up to the cap (`docs/stripe_spt.md`, run live).

## What Connect does not give

- **Only the platform's own connected accounts.** Shops outside it cannot be looked up.
- **No account search by name.** Leash indexes its accounts (`GET /v1/accounts`, `account.updated` webhooks).
- **`external_accounts` are payout accounts** (money leaving Stripe), not where customers pay; only returned to
  a controlling platform. Never the payee.
- **The IBAN is per customer**, on the merchant's account: there is no single merchant IBAN. Leash reads it per order.
- **`on_behalf_of` is not supported** for bank transfers; direct charges need the account's own capability.
- **Merchants not on Stripe**: EU Verification of Payee (Regulation (EU) 2024/886, mandatory since 9 October
  2025): the user's bank checks the IBAN against the payee name. It confirms the name, not the order or amount.

## Demo vs production

| | Demo (one Stripe test account) | Production (Stripe Connect) |
|---|---|---|
| Merchants | Customers in one account (`GET /v1/customers/search`) | connected accounts, `GET /v1/accounts/{acct}` |
| Merchant IBAN | `POST /v1/customers/{id}/funding_instructions` | the order's `next_action.display_bank_transfer_instructions` on the merchant's account |
| Order | PaymentIntent made by Leash | PaymentIntent made by the shop's checkout (direct charge) |
| History | the (user, merchant) Customer's PaymentIntents | same, with `Stripe-Account` |
| Paid | test helper `fund_cash_balance` | real SEPA transfer, `payment_intent.succeeded` webhook |

**Identical:** the mandate, the guard (`stripe_payee`, `stripe_order`), KNOWN / NEW / CHANGED, the bank lock,
the audit chain, the card rail.

**Not checked live:** a direct charge on a real connected account (our test account lists 0), and whether
`account_holder_name` there is the connected account's name (in the demo it is the account's own name).
