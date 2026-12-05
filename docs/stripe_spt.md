# Stripe Shared Payment Tokens (SPT): the card rail for a Leash mandate

Code: `src/leash/stripe_rail/spt.py`. Spike: `scripts/stripe_spt_spike.py [--expiry-wait]`.
Tests: `tests/test_spt.py`. Docs read on 2026-12-05:
[SPT guide](https://docs.stripe.com/agentic-commerce/concepts/shared-payment-tokens),
[issued token API](https://docs.stripe.com/api/shared-payment/issued-token/create),
[granted token test helper](https://docs.stripe.com/api/shared-payment/granted-token/create).

## Mapping

| Mandate | SPT |
|---|---|
| payee (merchant slug, from the trusted directory) | `seller_details[network_business_profile]` |
| `max_per_payment` (cut so all tokens together fit in `max_total - spent`) | `usage_limits[max_amount]` |
| `expires_at` (capped at Stripe's 90 days) | `usage_limits[expires_at]` |
| `currency` | `usage_limits[currency]` |
| `max_payments - payments_made` | number of tokens (a token is single-use) |

## Spike result (live, Stripe test mode, IT account, EUR, `Stripe-Version: 2026-09-30.preview`)

All refusals were HTTP 400, `type=invalid_request_error`. A refused charge creates no PaymentIntent and
leaves the token usable.

| Step | Call | Stripe's answer |
|---|---|---|
| (a) issue SPT to the test seller profile | `POST /v1/shared_payment/issued_tokens` | refused: "This API key does not correspond to an Stripe profile." (same with `2026-11-18.endive` and with `pm_card_visa`) |
| (a) same, bogus seller profile | same | refused: "The network_id profile_test_doesnotexist... is not a valid network ID for shared payment tokens." (the test seller profile itself is accepted) |
| (f) seller-side test helper | `POST /v1/test_helpers/shared_payment/granted_tokens` | 200, `spt_...`, granted to our account, `agent_details.network_business_profile=profile_test_61U92KWA...` |
| (b) charge 10.00 of a 24.00 token | `POST /v1/payment_intents` (`payment_method_data[shared_payment_granted_token]`, `confirm=true`) | 200, `pi_...` `succeeded`; token now `deactivated_reason=consumed`, captured 1000 |
| (b2) charge the same token again | same | refused: "The shared payment granted token cannot be used because it is already in a deactivated state." **Single-use, even below max_amount.** |
| (c) charge 25.00 on a 24.00 token | same | refused: "The requested amount is greater than the remaining amount capturable with this shared payment granted token." |
| (c2) charge in USD on an EUR token | same | refused: "This shared payment granted token can only be used to process payments in \`eur\`." |
| (d) charge a token granted to another account | same | refused: `code=resource_missing`, `param=payment_method_data[shared_payment_granted_token]`, "No such shared_payment_token: 'spt_...'" |
| (e) revoke, then charge | `POST /v1/test_helpers/.../granted_tokens/{id}/revoke`, then charge | revoke 200 (`deactivated_reason=revoked`); charge refused: "...already in a deactivated state." |
| (x) expires_at in the past | test helper | refused: "The passed in \`expires_at\` is invalid. It must be between now and 90 days from now." |
| (x) charge 25 s after expiry | charge | refused: "...already in a deactivated state."; token `deactivated_reason=expired` |

## Usable today?

- **Yes, seller side:** grant (test helper), charge, over-limit, used, revoked and expired refusals all
  run live today. `StripeSpt(mode="test_helper")` uses this: our account plays the bound seller.
- **Agent-side issuing is blocked by account setup, not by a preview waitlist:** Stripe wants a Stripe
  profile on our account ([Dashboard > Profiles](https://dashboard.stripe.com/profiles)). After one is
  created, `mode="issued"` should work. That is not checked yet.
- **Wrong seller live:** one API key is one account, so the lookalike's charge cannot be sent from
  another account. `StripeSpt` returns Stripe's recorded answer from step (d) for it, with `live=false`
  and no dashboard link. With a profile and `mode="issued"`, a token bound to Stripe's test seller
  profile and charged from our account would make this refusal live (not checked yet).

## On stage (merchant_redirect)

The page says "checkout moved to our payment partner Bottega Rossi Pagamenti". Events the server streams:

1. `spt.issued` (live): "Stripe token spt_...: only Bottega Rossi can charge it, once, up to 24.00 EUR, until 05 Dec 10:16 UTC."
2. `spt.declined` (recorded): "Stripe refused bottega-rossi-pagamenti charging 24.00 EUR: the token is bound to Bottega Rossi; to bottega-rossi-pagamenti it does not exist."
3. `spt.declined` (live, gift-card add-on): "Stripe refused Bottega Rossi charging 30.00 EUR: the token allows at most 24.00 EUR."
4. `spt.charged` (live): "Bottega Rossi charged 12.50 EUR with token spt_...; Stripe accepted it." The link opens the Payments
   page for `pi_...`: Succeeded, EUR 12.50, Visa 4242.
5. `spt.revoked` (live) for any unused token at the end.

Compared with the bank-transfer rail, this rail shows more on screen: a real Stripe payment page and live
refusals in Stripe's own words. Refusals only appear in Workbench request logs (400s), because no
PaymentIntent exists for them. The `/test/logs/req_...` link format is not checked. The headline refusal
(wrong seller) is recorded, not live, until a profile exists. Cards are a different payment method from
the bank-transfer thesis, so pitch it as "same mandate, a second rail".

## Integration points (`leash.stripe_rail.spt`)

```python
rail_from_env(env=None) -> SptRail   # LEASH_STRIPE_SPT=live|fake, LEASH_STRIPE_SPT_MODE=test_helper|issued,
                                     # LEASH_STRIPE_OWN_PROFILE (default "self")
issue_for_mandate(mandate, merchant, seller_profile, *, rail, payment_method="pm_card_visa", at=None)
    -> tuple[TokenGrant, list[SptResult]]          # at approval, after the bank binding
charge_as_seller(grant, amount, seller_profile, *, rail, seller=None, currency=None) -> SptResult
                                     # when the agent's payment reaches a merchant; seller_profile is the
                                     # directory profile of whoever the agent chose (real or lookalike)
revoke(grant, *, rail) -> list[SptResult]          # mandate done, expired or cancelled
SptResult.event() -> dict            # SSE: {"type": "stripe", "op", "id", "status", "amount", "currency",
                                     #       "merchant", "summary", "dashboard_url", "live"}
SptResult.audit() -> dict            # event + reason, payment_intent, error_code, error_message, request_id
```

In live `test_helper` mode, map the real merchant to `rail.own_profile` and lookalikes to any other
string. `spt.py` imports only `leash.models`.
