# Leash presentation

Five-slide, image-led HTML deck for *Hack the Transaction*.

## Present

Open `index.html` through a web server. Use `Left` and `Right` to navigate, `F` for fullscreen, and `P` to print or save as PDF. The print stylesheet produces one 16:9 page per slide. Direct links use `#1` through `#5`.

## Slides

1. Product promise and animated GIF A.
2. The poisoned-page problem and the 60-run smoke-test results.
3. Why prompt injection cannot redirect the payment: user-owned structure, approval, the deterministic guard, and the OBP counterparty, limits, and restricted view.
4. Unprotected versus protected outcomes with product screenshots.
5. Investigator evidence, interactive demo, and source-code links.

Figures come from `data/eval/results.md` and `data/eval/sonnet/results.md`: 3/30 Haiku and 7/30 Sonnet attacked runs paid an attacker, for €168.70 combined. Both locks stopped all 10 requests. There were 0 wrongly blocked honest purchases in 40 runs. This is a smoke test, not a benchmark.

## Assets

- `leash-demo.gif`: final GIF A from the Claude Code session.
- `check.webp`, `stripe-history.webp`: frames from the recorded live demo.
- `unprotected.webp`, `refused.webp`, `investigator.webp`: product screenshots from the same session.
- `demo-qr.png`, `repo-qr.png`: QR codes for the public demo and repository.

The deck has no external runtime dependencies, tracking, API calls, or credentials.

## Publish

Copy this directory to `public/leash/slides/` in `eddii1/site`, run `npm run build` there, and push `main`. GitHub Pages publishes it at `https://eduardtudoran.com/leash/slides/`.
