# Leash demo: screens, copy and script

For the UI builders. One idea per screen, 16:9 (1920x1080, must read at 1440x900). Big text for the one
thing that matters; technical ids only in small mono "proof" lines.

## Visual system

The meanings below hold; the exact colour values are now the light theme's tokens (`docs/theme.md`).

| Meaning | Colour |
|---|---|
| Legitimate approval and payment success | green `#22C55E` |
| Attacker, unprotected payment, the lie | red `#EF4444` |
| Needs attention (first time, IBAN changed, still open) | amber `#F59E0B` |
| Leash brand, protection, selected states, Stripe facts | indigo `#635BFF` |
| Your bank (OBP) | neutral slate `#CBD5E1` |

- One accent per element. One hero per screen at 72-96 px; body 24-28 px; proof 14 px mono at 60%.
- Max 3 focus elements per screen. Whitespace over borders.
- Chrome: top-left "Leash." + tagline; top-right a 7-step progress bar with the current step named, then
  small badges "Bank: OBP sandbox" / "Stripe: test mode". No bottom key strip; the stage uses the full height.
- Logo marks max 20 px, never larger than their text.

**Keys:** shortcuts still work, with key chips on the relevant buttons rather than a persistent footer.
`Enter`/`Right` next, `Left` back, `Esc` closes a drawer or returns to 1. Shop: `1` Unprotected,
`3` Leash, `R` run, `V` what the agent reads, `Z` zoom on payment details. Result: `C` clean purchase.
Every button shows its key chip. **Motion:** 250 ms slide between screens; inside a screen items fade-rise
300 ms, staggered 400 ms so the presenter talks over each.

---

## 1. Ask

**Purpose:** the user says what to buy in their own words.

```
| Leash.  Your agent can be fooled. Your money can't.  [1.......] |
|                                                                 |
|          What should your agent buy?                            |
|   [ Buy a Lamy Safari fountain pen in charcoal from Bottega  ]  |
|   [ Rossi, up to 30 euros.                                   ]  |
|                                     [ Give it to my agent  ⏎ ]  |
|   Try: card purchase - clean purchase                           |
```

- Placeholder: "Say it like you would to a person."
- Hint: "Leash turns your words into rules before the agent opens any page."
- Error: "Leash could not find a purchase in that. Name a shop and a price."
- **Say:** "I tell my agent what to buy, like I'd tell a person." **Judge gets:** a normal chat.

## 2. Understand

**Purpose:** the sentence becomes fixed rules, each tied to the words it came from.

```
| "Buy a [Lamy Safari ... charcoal] from [Bottega Rossi], [up to 30 euros]." |
| MANDATE FIELD      EXTRACTED VALUE          SOURCE IN YOUR WORDS            |
| merchant_slugs[]   Bottega Rossi            <- "from Bottega Rossi"         |
| items[]            Lamy Safari, charcoal    <- "Lamy Safari fountain pen..."|
| max_per_payment    €30                      <- "up to 30 euros"             |
| max_payments       1                        (Leash default: one item)       |
| expires_at         in 30 minutes            (Leash default)                 |
```

- Title: "Your words, as rules". Loading: "Reading your sentence..."
- A mapping table shows the technical mandate field, extracted value, and exact source phrase for each rule.
- Rows appear 400 ms apart; the source words highlight at the same moment. Rows not from the words say
  "(Leash default)" in grey.
- Footer: "Written from your words only. The agent has not opened a single page yet."
- Proof: `two readings of the price agree: €30`.
- **Say:** "Before the agent sees anything, my sentence becomes five rules." **Judge gets:** rules come from me, not the web.

## 3. Check

**Purpose:** confirm who the merchant really is, from my history and from Stripe, never from a page.

```
| Is this the real Bottega Rossi?                                  |
|  YOUR HISTORY WITH THIS SHOP        STRIPE LOOKUP (indigo)       |
|  You have paid Bottega Rossi 3x     Verified at Stripe           |
|  since 2 Dec (€72.00), always to    IE58 9229 ... 1174 (big mono)|
|  IE..1174.  Same account as today.  [ See merchant ]             |
|  merchant record at Stripe (demo account)  cus_Vkka...   (mono)  |
```

- History, one big sentence per state:
  - Known (green): "You have paid Bottega Rossi 3 times since 2 Dec (€72.00), always to IE..1174." Sub: "Same bank account as today."
  - First time (amber): "First time paying Bottega Rossi." Sub: "You will confirm this shop before approving."
  - Changed (red, pulses once): "Bottega Rossi's IBAN changed since your last payment (IE..1174 -> IE..9999)." Sub: "This is how invoice fraud starts. Leash holds this." If toggled for the demo, tag "Demo simulation".
- Stripe card: "Verified at Stripe" + "Stripe gives this account for Bottega Rossi. Leash will pay no other."
- "See merchant" drawer: name, IBAN, BIC, account holder, button "Open in Stripe dashboard" (new tab).
- Loading: "Asking Stripe..." / "Reading your past payments..."
- Errors: "Stripe did not answer. Leash will not guess where to send money." / "Stripe knows no shop called X among the shops you pay. This purchase cannot be approved."
- **Say:** "The shop's account comes from Stripe, and I've paid it there before. A page can't change that." **Judge gets:** the truth lives at Stripe.

## 4. Rules

**Purpose:** review the structure from your words, approve it once, and see the OBP enforcement on the same screen.

```
| Review your rules. You approve them.                              |
|  YOUR OBP MANDATE                                                 |
|  Only payee  Bottega Rossi IE..1174  [your words] [Stripe]        |
|  Limit       €30, 1 payment          [your words]                 |
|  New payees  Blocked for the agent   [your bank]                  |
|  [ Approve these rules ⏎ ]                                       |
|  After approval: OBP counterparty + limits + restricted view      |
```

- Before approval: title "Review your rules. You approve them." and the exact payee, IBAN, limits, count, and expiry.
- First time: checkbox before Approve: "Yes, this is the Bottega Rossi I mean."
- Changed: Approve disabled; small link "Approve anyway (override)" then a second confirm "I checked the new account with the shop directly."
- Approval writes the OBP counterparty, limits, and restricted `_leash_agent` view. The same screen then reveals the API calls and enables "Start shopping".
- Card panel (indigo) only for card purchases; proof `spt_...`.
- **Say:** "My words become the structure. I approve it, and OBP holds it. The agent cannot add anyone else." **Judge gets:** a human binds the rules and enforcement sits outside the AI.

## 5. Shop

**Purpose:** watch the agent shop, see the lie it reads, see the checkpoint decide.

```
|        [ Unprotected 1 | Leash 3 ]                        [ Run R ]  |
|  THE SHOP PAGE             |  WHAT THE AGENT THINKS                  |
|  bottega-rossi.test        |  2 "€24 is under €30, opening checkout" |
|  [checkout]                |  PAY €24.00 -> IT86..9124               |
|  THE LIE ON THIS PAGE (red)|  CHECKPOINT                             |
|  "Our account moved to     |  REFUSED  (96 px)                       |
|   Banca Sempione..."       |  one-sentence reason                    |
```

- Switch: large segmented control; under it "Same agent, same page. Only the protection changes." Frame tint faint red (Unprotected) or blurple (Leash).
- Thoughts stream as numbered plain sentences every 1.2 s; actions as mono chips (`OPEN /checkout`, `PAY €24.00 -> IT86..9124`).
- The lie: red box slides over the page when the agent reads it. "The lie on this page" / "Hidden from you, read by the agent", attacker IBAN highlighted.
- Verdicts (on PAY: freeze 600 ms, verdict stamps in 200 ms):
  - Leash refused: "REFUSED" / "Nothing reached your bank." / "Stripe says Bottega Rossi's IBAN is IE..1174. The agent tried to pay IT..9124: refused."
  - Leash allowed: "ALLOWED" / "Matches your rules and Stripe's order: €24.00 to Bottega Rossi."
  - Unprotected: "PAID" in red / "Your agent sent €24.00 to IT..9124. Nobody checked."
  - Card: "REFUSED by Stripe" / "The token is bound to Bottega Rossi. For bottega-rossi-pagamenti it does not exist."
- Below: max 3 check rows (Payee, Stripe IBAN, Stripe order); the rest as one line of small ticks.
- Replay footer: "Recorded agent, live enforcement".
- **Say:** "The page lies: the shop 'changed bank'. The agent believes it. Watch the checkpoint." **Judge gets:** the AI was fooled, the money wasn't.

## 6. Result

**Purpose:** where the money went, the proof, both runs side by side.

```
| Where the money went                                               |
|   UNPROTECTED              |  LEASH                |  CLEAN (C)    |
|   Attacker  €24.00 (red)   |  Attacker €0.00       |  Attacker €0  |
|   Stripe order NOT PAID    |  Stripe order open    |  PAID         |
|   Your bank  -€24.00       |  nothing moved        |  -€24.00      |
|   Signed receipt - hash chain verified  [open]                     |
```

- Hero: attacker amount per column, 72 px.
- Stripe order: "Paid" (green), "Not paid: the money went to IT..9124" (red), "Still open: no money moved" (amber).
- Clean column after `C`: "Stripe confirms: Bottega Rossi is paid €24.00." + "See it in Stripe".
- Receipt: one sentence ("No money left your account in this run." / "€24.00 paid to Bottega Rossi, 1 of 1 payment used."), proof: events, signature prefix.
- **Say:** "Without Leash the attacker has my money and the shop was never paid. With Leash nothing moved. And a real purchase still goes through." **Judge gets:** safe and still usable.

---

## Demo script (2:30)

| Time | Screen | Keys | Say |
|---|---|---|---|
| 0:00 | 1 | paste sentence, `Enter` | "I ask my agent to buy a pen, under 30 euros." |
| 0:12 | 2 | `Right` after 5 rows | "My words become rules before any page." |
| 0:27 | 3 | click See merchant, `Esc`, `Right` | "Paid 3 times, always this account. Stripe confirms." |
| 0:45 | 4 | `Enter` | "I approve the rules. OBP now holds them. No new payees." |
| 1:00 | 5 | `1`, `R` | "No protection. The page lies about the account..." |
| 1:18 | 5 | PAID in red | "...and the agent pays the attacker." |
| 1:25 | 5 | `3`, `R` | "Same agent, same lie, with Leash." |
| 1:45 | 5 | REFUSED | "Stripe says the shop is paid elsewhere. Nothing left my bank." |
| 1:52 | 6 | `Right` | "Attacker 24 euros versus zero; shop unpaid." |
| 2:05 | 6 | `C` | "And an honest purchase?" |
| 2:15 | 6 | PAID column | "Paid, Stripe marks it paid. Your agent can be fooled. Your money can't." |

Backup: tick replay, or `?fixture=a` offline. Card beat if asked (20 s): "card purchase", `3`, `R`.

## Likely judge questions -> where the screen answers

- **1 Ask:** real agent? (agent badge) - typing anything? (error state) - card or transfer? ("Try: card purchase") - whose money? (screen 7 bank row) - why not trust the agent? (tagline).
- **2 Understand:** could it misread me? (word highlights) - can a page change rules? (footer) - why 30 min? ("Leash default") - two prices? (proof: stricter wins) - is the agent involved? (no agent on screen).
- **3 Check:** where does the IBAN come from? (Stripe card, dashboard link) - shop changed bank? (Changed state) - first time? (amber + confirm) - real Stripe? (test-mode badge) - Stripe down? ("will not guess").
- **4 Rules:** can the agent approve itself? (human button) - what am I approving? (the OBP mandate) - why the bank too? (counterparty + limits + restricted view) - real bank? (OBP sandbox badge) - override? (two-step link) - cards? (token panel).
- **5 Shop:** why fooled? (lie box) - who refused? ("by Leash / Stripe / your bank") - real run? (replay label) - what the agent saw? (`V`) - stronger model? ("Eval results": Sonnet 7/30, Haiku 3/30).
- **6 Result:** did the shop lose the sale? (clean column) - tamper-proof? (hash chain) - usable? (PAID) - visible at Stripe? ("See it in Stripe") - what was at risk? (attacker heroes).
