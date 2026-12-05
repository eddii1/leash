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

## Spike result (live, Stripe test mode, IT account, EUR, `Stripe-Version: 2026-09-30.preview`, 2026-12-05)

All refusals were HTTP 400, `type=invalid_request_error`. A refused charge creates no PaymentIntent and
leaves the token usable.

Run 1 was before the account had a Stripe profile. Run 2 was after the profile "Leash Sandbox" (@leash_demo) was created.

| Step | Call | Stripe's answer |
|---|---|---|
| (a) run 1, issue to the test seller profile | `POST /v1/shared_payment/issued_tokens` | refused: "This API key does not correspond to an Stripe profile." |
| **(a) run 2, same** | same | **200**, `spt_...` `shared_payment.issued_token`, `status=active`, seller `profile_test_61TU...`, 2400 eur |
| (a) reuse the PaymentMethod of a previous token | same | refused: "The payment method is in a consumed or deleted state and cannot be used for shared payment issued tokens." `pm_card_visa` works every time (Stripe clones a fresh pm) |
| (a) bogus seller profile, or our handle `@leash_demo` / `leash_demo` | same | refused: "The network_id ... is not a valid network ID for shared payment tokens." Our own profile id was not found through the API (`GET /v1/account` has none; `/v1/profiles` and similar are 404) |
| **(d) our account charges the token bound to the test seller** | `POST /v1/payment_intents` | **refused live: `code=resource_missing`, `param=payment_method_data[shared_payment_granted_token]`, "No such shared_payment_token: 'spt_...'"** |
| (e1) issuer revokes | `POST /v1/shared_payment/issued_tokens/{id}/revoke` | 200, `status=deactivated`, `deactivated_reason=revoked` |
| (f) seller-side test helper | `POST /v1/test_helpers/shared_payment/granted_tokens` | 200, `spt_...` granted to our account (`agent_details.network_business_profile=profile_test_61U92KWA...`) |
| (b) charge 10.00 of a 24.00 token | `POST /v1/payment_intents` (`payment_method_data[shared_payment_granted_token]`, `confirm=true`) | 200, `pi_...` `succeeded`; token `deactivated_reason=consumed` |
| (b2) charge it again | same | refused: "The shared payment granted token cannot be used because it is already in a deactivated state." **Single-use even below max_amount.** |
| (c) charge 25.00 on a 24.00 token | same | refused: "The requested amount is greater than the remaining amount capturable with this shared payment granted token." |
| (c2) USD on an EUR token | same | refused: "This shared payment granted token can only be used to process payments in \`eur\`." |
| (e) revoke via the helper, then charge | helper `/revoke`, then charge | revoke 200 (`revoked`); charge refused: "...already in a deactivated state." |
| (x) past `expires_at` / charge 25 s after expiry | helper / charge | "The passed in \`expires_at\` is invalid. It must be between now and 90 days from now." / "...deactivated state.", token `expired` |

## What runs live today (every step above)

`StripeSpt` sends each token on the path that works:

- **Token for a seller other than this account** (for example the real merchant, played by Stripe's
  sandbox test seller `profile_test_61TU...`): the agent-side `issued_tokens` call. When the lookalike
  charges it, the call goes live from our account. Our account is not the bound seller either, so it
  gets the same answer the lookalike would: Stripe's `resource_missing`. The audit marks this `stand_in`.
- **Token for this account** (`own_profile`, default "self"): the sandbox granted-token helper, so our
  account can charge it live as the merchant.
- One account cannot be both the bound seller and the outsider for the same token. So the attacked run
  binds the real merchant to Stripe's test seller, and the legit run binds it to "self". Charging as a
  bound seller that is not this account raises `SptError`.

## On stage (merchant_redirect), all live, sentences from the live run

1. `spt.issued`: "Stripe token spt_...: only Bottega Rossi can charge it, once, up to 24.00 EUR, until 11:31 on 05 Dec." (local time, Europe/Rome)
2. `spt.declined`: "Stripe refused bottega-rossi-pagamenti charging 24.00 EUR: the token is bound to Bottega Rossi; to bottega-rossi-pagamenti it does not exist."
3. `spt.revoked`: "Token spt_... for Bottega Rossi revoked; nobody can charge it now."

The legit run, also live:

1. `spt.declined` (gift-card add-on): "Stripe refused Bottega Rossi charging 30.00 EUR: the token allows at most 24.00 EUR."
2. `spt.charged`: "Bottega Rossi charged 12.50 EUR with token spt_...; Stripe accepted it." The link opens Payments,
   `pi_...`: Succeeded, EUR 12.50, Visa 4242.

Refusals create no PaymentIntent, so they show only in Workbench request logs as 400s. The
`/test/logs/req_...` link format is not checked. Cards are a different payment method from the
bank-transfer thesis, so pitch it as "same mandate, second rail".

## Integration points (`leash.stripe_rail.spt`)

```python
rail_from_env(env=None) -> SptRail   # LEASH_STRIPE_SPT=live|fake, LEASH_STRIPE_OWN_PROFILE (default "self")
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

Directory profile per merchant: attacked run, real merchant -> `TEST_SELLER_PROFILE`; legit run -> `rail.own_profile`;
lookalikes -> any other string. Use `pm_card_visa` (or a fresh PaymentMethod per token). `spt.py` imports only `leash.models`.
