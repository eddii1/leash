# Leash one-page pitch

A single A4 page covering the attack, measured losses, the approved mandate, OBP enforcement, evaluation results, intended customers, and demo/source links.

## Files

- `index.html`: pitch content and links.
- `pitch.css`: screen layout and dedicated A4 print layout.
- `assets/`: QR code and protected-payment screenshot.
- `leash-one-page-pitch.pdf`: generated one-page PDF.

## Regenerate

Serve the repository, open `docs/one-page-pitch/` in Chrome, and print with backgrounds enabled. The print stylesheet produces exactly one A4 page. The mobile media query applies only to screens, so it cannot change the print layout.

## Publish

Copy this directory to `public/leash/pitch/` in `eddii1/site`, run `npm run build`, and push `main`. The HTML page is published at `https://eduardtudoran.com/leash/pitch/`, with the PDF at `https://eduardtudoran.com/leash/pitch/leash-one-page-pitch.pdf`.
