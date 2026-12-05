"""Stripe in Leash.

- `api.py`, `fake.py`, `rail.py`: the bank-transfer rail. Merchant identity and payment details come from
  Stripe (a Stripe-issued IBAN per merchant, a PaymentIntent per checkout), never from the page.
  See docs/stripe.md.
- `spt.py`: Shared Payment Tokens, the card-token rail.

Import the submodules directly; this package imports nothing on purpose.
"""
