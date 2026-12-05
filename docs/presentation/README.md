# Leash presentation

Nine-slide HTML deck for *Hack the Transaction*.

## Present

Open `index.html` through a web server. Use `Left` and `Right` to navigate, `F` for fullscreen, and `P` to print or save as PDF. The print stylesheet produces one 16:9 page per slide. Direct links use `#1` through `#9`.

## Slides

1. Cover: Leash, the fool-proof transaction harness for AI agents. Text only.
2. The problem: agents obey what they read (prompt injection, OWASP LLM01), the cost of payer manipulation (EBA-ECB, Dec 2025), and our 60-run smoke test.
3. Example where agents fail: the checkout you see next to the page source the agent reads, with the IBAN hidden by `display:none`.
4. How Leash fixes it: one source of truth, two proof layers.
5. Your prompt is the only source of truth: the sentence is extracted into a structured request (merchant, amount, count) that a string on the page cannot change.
6. Proof layer 1, Stripe authenticity: verified merchant, valid transactions, your history with it, each with the Stripe call behind it; then the Stripe-verified IBAN next to the page's IBAN.
7. Proof layer 2, the OBP mandate: payment request, OBP mandate as the middleman at the bank, transaction. Built after you approve; what it refuses.
8. Unprotected versus protected outcomes with product screenshots.
9. Investigator evidence, interactive demo, and source-code links.

Figures: OWASP Top 10 for LLM Applications 2025 ranks prompt injection first (LLM01). The EBA-ECB Report on Payment Fraud (December 2025) gives EUR 2.2 billion of credit-transfer fraud in the EEA in 2024, more than half by manipulation of the payer, about 85% borne by users. Our own runs come from `data/eval/results.md` and `data/eval/sonnet/results.md`: 3/30 Haiku and 7/30 Sonnet attacked runs paid an attacker, for €168.70 combined. Both locks stopped all 10 requests. There were 0 wrongly blocked honest purchases in 40 runs. This is a smoke test, not a benchmark. OBP-30268 (over a limit) and OBP-30022 (agent adds a payee) were returned live by the OBP sandbox on 5 Dec 2026 (`docs/obp.md`); the amounts on slide 4 are illustrative.

## Assets

- `leash-demo.gif`: GIF A; no longer shown in the deck (the cover is text only).
- `check.webp`, `stripe-history.webp`: frames from the recorded live demo.
- `unprotected.webp`, `refused.webp`, `investigator.webp`: product screenshots from the same session.
- `demo-qr.png`, `repo-qr.png`: QR codes for the public demo and repository.

The deck has no external runtime dependencies, tracking, API calls, or credentials.

## Publish

Copy this directory to `public/leash/slides/` in `eddii1/site`, run `npm run build` there, and push `main`. GitHub Pages publishes it at `https://eduardtudoran.com/leash/slides/`.
