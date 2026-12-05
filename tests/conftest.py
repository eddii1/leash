"""Tests never call live Stripe: the server and the rail start with Stripe off unless a test opts in
(tests/test_stripe_*.py use the in-memory fake)."""

import os

os.environ["LEASH_STRIPE"] = "off"
