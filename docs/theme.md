# Leash theme (Stripe-ecosystem light)

Look at home next to stripe.com, Docs and the Dashboard, but stay Leash: keep the "Leash." wordmark, never use Stripe's logo or imitate a Stripe page. Tokens: `web/theme.css`, loaded first.

## How it was adopted
1. `theme.css` is linked first in `web/index.html` (and `web/run/dev.html`).
2. The old token blocks in `shell.css` and on `.lr` in `run.css` were removed; the legacy aliases in `theme.css` (`--ink`, `--paper`, `--good`...) flip the older rules to light.
3. Literal colours were replaced by hand with the table at the end of this page.

## Palette and meaning
| Token | Value | Meaning |
|---|---|---|
| `--bg` | #F6F9FC | page |
| `--surface` | #FFFFFF | cards, top bar, drawer |
| `--text` | #0A2540 | headings, values; also the neutral action colour (primary button, current step) |
| `--text-soft` / `--text-muted` / `--text-faint` | #425466 / #697386 / #A3ACB9 | body / secondary / disabled only |
| `--border` / `--border-strong` / `--divider` | #E3E8EE / #C1C9D2 / #EBEEF1 | lines |
| `--ok` (text, bg, border) | #0B8A4F (#006F3A, #D7F7C2, #A6EB84) | legitimate approval and payment success only |
| `--bad` | #DF1B41 (#B3093C, #FFE7F2, #FFCCDF) | attacker and unprotected payment |
| `--warn` | #E8A30B (#A82C00, #FCEDB9, #FCD579) | attention, still open |
| `--stripe` | #635BFF (#533AFD, #EEEDFF, #C9C6FF) | Leash brand, protection and selected states, Stripe facts |
| `--bank` | #3C4F69 (#EEF2F7, #C7D2E0) | your bank (OBP) |
| `--code-*` | bg #0A2540, keys #80E9FF, strings #A2F5BF, numbers #FFCB8E, bool #F7B3F7 | code/JSON panels |

`*-bg-soft` tints large panels; `*-bg` is for pills.

## Type
System stack only, no web fonts. Sizes unchanged (`--fs-hero` ... `--fs-proof`). Weights: hero 500 (`-.025em`), titles 600 (`-.015em`), body 400, labels 600 uppercase `.06em`. Stripe headlines are large and light: drop 700-750 to 500-600.

## Components
- `.card`: white, 1px `--border`, radius 12, `--shadow-sm`. Variants `.is-ok/.is-bad/.is-warn` (tinted), `.is-stripe/.is-bank` (3px left edge).
- `.btn-primary` navy pill; `.btn-secondary` white with border; `.btn-stripe` blurple, only for actions that go to Stripe; `.btn-ok`, `.btn-bad`; add `.btn-arrow` for the trailing arrow, `.btn-lg` for big.
- `.pill-ok/-warn/-bad/-stripe/-bank/-neutral`: Dashboard-style badges, radius 6, tinted, dark text. Not full pills.
- `.code` + `.code-head` + `.code-body`, token spans `.k .s .n .b .p`.
- `.table`: Dashboard list (uppercase muted header, divider rows, hover tint, `.num` right-aligned).
- `.strip-gradient` (4px bar above the top bar) and `.wash` (hero background). Nowhere else.
- `.chat`: keep the neutral border and shadow when its textarea is focused. Do not add the global blue focus ring to the composer or textarea.

## Do / don't
- Do: white cards on #F6F9FC, soft layered shadows, 1px borders, radius 8-16.
- Do: blurple for Leash branding, protection, selected states and Stripe facts. Keep green only for legitimate approval and payment success. Primary is navy.
- Don't: glows, white tints, neon text, gradients on buttons or text.
- Don't: white text on `--warn`; use `--warn-text` on `--warn-bg`.

## Old -> new (literal colours to replace by hand)
| Old | New |
|---|---|
| `rgba(242,244,247,.05)`, `rgba(255,255,255,.02)` hover/focus tints | `var(--hover-tint)` or `var(--focus)` |
| `rgba(242,244,247,.09)` mark, `.06` JSON line | `var(--mark-tint)` / `var(--code-hl)` |
| `rgba(242,244,247,.17/.2)` hot | `var(--mark-hot)` / `var(--code-hot)` |
| `rgba(242,244,247,.75/.6/.55)` text, `.proof` | `var(--text-soft)` / `var(--text-muted)` |
| `rgba(242,244,247,.35)` outline | `var(--focus)` |
| `.obp` `#0C1016` | `var(--code-bg)`, border `var(--code-border)` |
| `.jk #9FB4CF`, `.js #E2E8F0`, `.jn #F2D49B`, `.jb #8BD3C7` | `--code-key`, `--code-string`, `--code-number`, `--code-bool` |
| `#052E16`, `#062B1C` text on green | `#fff` |
| `#FF9A94`, `#FFB3AE`, `#FF8A84` | `var(--bad-text)` |
| `rgba(24,8,9,.95)` `.lr-lie` | `var(--bad-bg-soft)` + `--shadow-lg` |
| `rgba(8,10,14,.8)`, `rgba(4,6,10,.55)`, `rgba(10,13,18,.82)` scrims | `var(--scrim)` (zoom tag: `var(--surface-inverse)`) |
| `#1F2633` `.lr-act.pay` | `var(--surface-inverse)`, white text |
| `rgba(0,0,0,.5)` shadows, glows | `var(--shadow-xl)` / remove |
| `rgba(99,91,255,.x)` | `var(--stripe-bg)` / `var(--stripe-border)` |
| `rgba(239,68,68,.x)` / `rgba(34,197,94,.x)` frame tints | `var(--bad-border)` / `var(--ok-border)` |
| radius 22-24px / 18px (`--r`) / 14px buttons | `--radius-xl` / `--radius-lg` / `--radius-pill` |
| `border: 1.5px` | `1px` |
| `font-weight: 700-750` | 600 (titles 600, hero 500) |
