# OBP live adapter: endpoints, bodies, error codes

How `src/leash/bank/obp.py`, `scripts/obp_setup.py` and `scripts/obp_checks.py` talk to the OBP sandbox,
and where each fact comes from.

Sources, read on 2026-12-04:
- The sandbox `https://apisandbox.openbankproject.com/obp/v7.0.0/root` reports `git_commit 2325cc59`.
- The OBP-API source checkout is at `2219a0b` (one merge after `2325cc59`). I diffed every file cited below
  between the two commits: none of the cited code changed. File paths are relative to
  `obp-api/src/main/scala/code/`. Files marked "(git)" are not in the sparse checkout; read them with
  `git show HEAD:obp-api/src/main/scala/code/<path>`.
- Resource docs: `obpdocs/rd_v7.0.0.json` (operation ids below, e.g. `OBPv5.1.0-createCounterpartyLimit`).
- The public endpoint `GET /obp/v2.1.0/banks/rbs/transaction-request-types` lists SEPA, COUNTERPARTY,
  ACCOUNT, FREE_FORM, SANDBOX_TAN, ACCOUNT_OTP, SIMPLE as enabled.

This page was first written from the source and docs, before any login. What was then run live on the
sandbox (2026-12-05) is in "Live sandbox results" below; items still marked **UNVERIFIED - check live** follow
from source or docs only. `scripts/obp_setup.py` and `scripts/obp_checks.py` exercise them.

## Authentication (DirectLogin)

| | |
|---|---|
| Login | `POST /obp/v6.0.0/my/logins/direct`, no body, header `DirectLogin: username=U,password=P,consumer_key=K` |
| Answer | `201 {"token": "..."}` |
| Every other call | header `DirectLogin: token=T` |

- Header parsing: `api/DirectLoginRoutes.scala:62-79` strips the `DirectLogin` prefix, splits on `,`, then on
  the first `=`, trims, strips surrounding quotes. There is no escaping, so a password with a comma cannot
  be sent (`directlogin_login_header` refuses it with `ObpConfigError`).
- Token header: `api/util/APIUtil.scala:2940-2945` accepts `DirectLogin: token=T` (preferred) and
  `Authorization: DirectLogin token=T` (deprecated). Resource doc `OBPv6.0.0-directLoginEndpoint`
  gives the same two forms.
- 201 status: `DirectLoginRoutes.scala:110-117` (`executeFutureCreated`).
- **Only the last token issued for a user and consumer is valid** (`api/directlogin.scala:241-255`,
  `isNotLastIssuedToken`). Two processes logged in as the same user with the same consumer key keep
  invalidating each other. `ObpClient.request` logs in again once on 401 and retries; a 401 comes
  before any money moves. Do not run the setup or checks script while the server is serving a demo.
- Login errors: OBP-20004 invalid credentials, OBP-20009 invalid consumer, OBP-20012 bad parameters
  (resource doc). They raise `ObpAuthError` with `.code`.

## Error format and mapping

OBP errors are `{"code": <http status>, "message": "OBP-xxxxx: text"}`
(`api/v1_2_1/JSONFactory1.2.1.scala:58`, written by `api/util/http4s/ErrorResponseConverter.scala` (git)
line 125). `parse_obp_error` takes the `OBP-\d+` before the first colon as `error_code` and the whole
message as `error_message`.

Transaction requests (`transaction_result` in `obp.py`):

| OBP answer | BankResult |
|---|---|
| 2xx, `status: COMPLETED` | `ok=True, status="COMPLETED", transaction_id=transaction_ids[0]` |
| 2xx, `status` INITIATED or NEXT_CHALLENGE_PENDING with a non-empty `challenges` list | `ok=False, status="CHALLENGE"` |
| any other 2xx status | `ok=False, status=<that status>` |
| non-2xx | `ok=False, status="REJECTED", error_code="OBP-xxxxx", error_message=<full message>, raw={..., "http_status": n}` |
| no answer within 20 s | raises `ObpTransportError` ("outcome is unknown: check the account before retrying") |

Login, binding, balance and ledger failures raise `ObpError` (with `.code`, `.status_code`, `.endpoint`,
`.raw`): there is no BankResult for them.

## Error codes that matter here

From `api/util/ErrorMessages.scala`:

| Code | Line | Text (prefix) | When |
|---|---|---|---|
| OBP-30268 | 871 | Counterparty Limit Validation Error. | COUNTERPARTY request over a limit; the message continues with which limit and the numbers (`bankconnectors/LocalMappedConnectorInternal.scala:1252-1274`). HTTP 400. |
| OBP-30022 | 466 | The current view does not have the permission: | Creating a counterparty through a view without `can_add_counterparty`. Full text: `... permission: can_add_counterparty. Please use a view with that permission or add the permission to this view.` HTTP 403 (`api/v4_0_0/Http4s400.scala:2989-2993`). |
| OBP-30017 | 459 | Counterparty not found. Please specify a valid value for COUNTERPARTY_ID. | Unknown counterparty id. |
| OBP-40002 | 1090 | Insufficient authorisation to create TransactionRequest. | The view has neither `can_add_transaction_request_to_any_account` nor `can_add_transaction_request_to_beneficiary` (and no `CanCreateAnyTransactionRequest` role). Not type specific, see Gaps. |
| OBP-30012 | 454 | Counterparty not found. Please specify a valid value for IBAN. | SEPA to an IBAN that no counterparty of the account carries as secondary routing. |
| OBP-30013 | 455 | The account can not send money to the Counterparty... | Counterparty with `is_beneficiary: false`. |
| OBP-30014 | 456 | Counterparty already exists. | Same counterparty name on the same bank, account and view. |
| OBP-30074 | 554 | Bank Account not found. Please specify a valid value for iban. | Counterparty whose PRIMARY routing scheme is `IBAN` and whose IBAN is not an OBP account. |
| OBP-30264 | 867 | Counterparty limit already exists. | POST limits twice for the same bank, account, view, counterparty. |
| OBP-20017 | 258 | Current user does not have access to the view. | Caller has no account access to the view in the URL. |
| OBP-30216 | 836 | Entitlement already exists for the user. | Setup re-run (HTTP 409); treated as success. |
| OBP-40013 | 1107 | Invalid Charge Policy. | `charge_policy` not SHARED, SENDER or RECEIVER. |

## Bank contract, method by method

Paths use `B` = `OBP_BANK_ID`, `A` = `OBP_ACCOUNT_ID`. All amounts are sent as strings with two decimals.

### bind_mandate (owner token)

For each payee:

1. `POST /obp/v4.0.0/banks/B/accounts/A/owner/counterparties` (`OBPv4.0.0-createCounterparty`,
   `api/v4_0_0/Http4s400.scala:2978-3040`). Body (all fields are required by `PostCounterpartyJson400`,
   `api/v4_0_0/JSONFactory4.0.0.scala:673-687`):
   ```json
   {"name": "Bottega Rossi #a1b2c3", "description": "Leash mandate <id>", "currency": "EUR",
    "other_account_routing_scheme": "EXTERNAL_IBAN", "other_account_routing_address": "<IBAN>",
    "other_account_secondary_routing_scheme": "IBAN", "other_account_secondary_routing_address": "<IBAN>",
    "other_bank_routing_scheme": "", "other_bank_routing_address": "",
    "other_branch_routing_scheme": "", "other_branch_routing_address": "",
    "is_beneficiary": true, "bespoke": []}
   ```
   - `description` at most 36 characters (`Http4s400.scala:3002`).
   - A random suffix makes every counterparty fresh: the name must be unique per view (OBP-30014), and
     limit counters sum all COMPLETED requests to a counterparty id ever made from the account
     (`LocalMappedConnectorInternal.scala:695-719`, `bankconnectors/LocalMappedConnector.scala:893-926`).
   - Why the IBAN is in the SECONDARY routing: at payment time `getBankAccountFromCounterparty`
     (`model/BankingData.scala` (git) line 485) resolves a counterparty with bank scheme `OBP`, or account
     scheme `OBP`/`ACCOUNT_NUMBER`/`IBAN`, to a real OBP account. With primary scheme `IBAN` and an external
     IBAN the payment fails with OBP-30074. Any other primary scheme gives an external payee ("fake
     account") that settles into the bank's `OBP-OUTGOING-SETTLEMENT-ACCOUNT`
     (`LocalMappedConnector.scala` `savePayment`, settlement accounts created with every bank,
     `LocalMappedConnector.scala:3680-3700`). SEPA finds counterparties by
     `other_account_secondary_routing_address` (`metadata/counterparties/MapperCounterparties.scala` (git)
     lines 178-184), and OBP's own error text says to put the IBAN there (`api/util/NewStyle.scala:1384-1395`).
     `EXTERNAL_IBAN` is our neutral label for the primary scheme. **UNVERIFIED - check live**: check (c).
   - The counterparty is created on view `owner`; the payment through `_leash_agent` still finds it,
     because the lookup ignores the view (`LocalMappedConnector.scala:1729-1733`).

2. `POST /obp/v5.1.0/banks/B/accounts/A/views/_leash_agent/counterparties/CP/limits`
   (`OBPv5.1.0-createCounterpartyLimit`, `api/v5_1_0/Http4s510.scala:3696-3725`, answer 201). Body
   (all eight fields required by `PostCounterpartyLimitV510`, `api/v5_1_0/JSONFactory5.1.0.scala:305-314`):
   ```json
   {"currency": "EUR", "max_single_amount": "<max_per_payment>",
    "max_monthly_amount": "<max_total>", "max_number_of_monthly_transactions": <max_payments>,
    "max_yearly_amount": "<max_total>", "max_number_of_yearly_transactions": <max_payments>,
    "max_total_amount": "<max_total>", "max_number_of_transactions": <max_payments>}
   ```
   - **The limit must be on `_leash_agent`, not on `owner`.** Limits are stored per
     (bank, account, view, counterparty) (`counterpartylimit/MappedCounterpartyLimit.scala` (git) lines 48-60)
     and the COUNTERPARTY request looks them up with the view of its own URL
     (`LocalMappedConnectorInternal.scala:1133-1139`). A limit set on `owner` is never checked for a payment
     made through `_leash_agent`.
   - The owner therefore needs account access to `_leash_agent` (the middleware checks access to the URL view,
     `api/util/http4s/ResourceDocMiddleware.scala` (git) `validateView`); `obp_setup.py` step 7 grants it.
   - Monthly and yearly caps are set to the mandate total so only single, total and count bind.
     Every cap is checked with `>=` against (sum of past COMPLETED + this amount), in this order:
     single, monthly, monthly count, yearly, yearly count, total, count (`LocalMappedConnectorInternal.scala:1252-1274`).

**What approval shows of the binding** (`BankAdapter.binding_calls(mandate_id)`, the approve response's
`bank.obp`): the calls in order, each `{step, method, path, request, response, status, mode, source}`:

1. `"Create the payee (counterparty): <name>"`: the POST above, its exact body and OBP's answer.
2. `"Set the limits: <name>, on view _leash_agent"`: the limits POST, body and answer.
3. `"The agent's restricted access (view)"`: `request` is the definition `obp_setup.py` creates the view with
   (`obp.agent_view_definition()`), `response`/`status` null, `source: "as created by obp_setup.py"`: the owner
   cannot read a custom view back (`ensure_agent_view`, checked live 2026-12-05).

Live (`mode: "live"`, `source: "OBP answer"`) these are the bodies sent and received. The simulator
(`mode: "sim"`, `source: "OBP simulator"`) returns the same request bodies and OBP-shaped answers. No
credential ever appears: `obp.scrub` drops any key naming a token, password, consumer key, DirectLogin or
Authorization header, and replaces the passwords, the consumer key and the session tokens wherever they
occur (`tests/test_obp.py::test_binding_calls_carry_no_credential`). Next to it, `bank.rules` says where each
rule came from: payee name and limits "your words" (count and expiry "Leash default" when the sentence did
not state them), payee IBAN "Stripe" (or the bank's merchant directory with Stripe off), enforced by
"your bank (OBP)".

### pay_as_agent (agent token)

- IBAN (spaces removed, upper case) matches a mandate payee:
  `POST /obp/v4.0.0/banks/B/accounts/A/_leash_agent/transaction-request-types/COUNTERPARTY/transaction-requests`
  (`OBPv4.0.0-createTransactionRequestCounterparty`, route `Http4s400.scala:3218-3265`, logic
  `LocalMappedConnectorInternal.scala:739` and the COUNTERPARTY branch at 1103):
  ```json
  {"to": {"counterparty_id": "<CP>"}, "value": {"currency": "EUR", "amount": "10.00"},
   "description": "<reference>", "charge_policy": "SHARED"}
  ```
  Order inside OBP: view authorisation (OBP-40002) -> counterparty lookup (OBP-30017) -> limits (OBP-30268)
  -> beneficiary flag (OBP-30013) -> charge policy -> challenge threshold -> payment.
- IBAN not in the mandate: the executor asks the bank to add it as a payee with the agent token through
  `_leash_agent`: `POST /obp/v4.0.0/banks/B/accounts/A/_leash_agent/counterparties` with the same body as
  above. The view has no `can_add_counterparty`, so OBP answers 403 OBP-30022 (`Http4s400.scala:2989-2993`)
  and no payment request is sent. If OBP ever answers 2xx, the result is `ok=False, status="NOT_SENT"` with a
  message saying the view is misconfigured.

### pay_as_owner (owner token)

1. Make sure a counterparty with this IBAN as secondary routing exists on the account: list
   `GET /obp/v4.0.0/banks/B/accounts/A/owner/counterparties` once per process, else create one (same body).
   SEPA needs it: `LocalMappedConnectorInternal.scala:1440-1471` looks the IBAN up and fails with OBP-30012.
2. `POST /obp/v4.0.0/banks/B/accounts/A/owner/transaction-request-types/SEPA/transaction-requests`
   (`OBPv4.0.0-createTransactionRequestSepa`):
   ```json
   {"value": {"currency": "EUR", "amount": "49.50"}, "to": {"iban": "<IBAN>"},
    "description": "<reference>", "charge_policy": "SHARED"}
   ```
   SEPA requests carry no counterparty id (`transactionrequests/MappedTransactionRequestProvider.scala` (git)
   lines 113-116), so they are never checked against, nor counted in, counterparty limits.

### balance (owner token)

`GET /obp/v5.1.0/banks/B/accounts/A/views/owner/balances` (`Http4s510.scala:3634-3650`, needs
`can_see_bank_account_balance` on the view) -> `balances[0].amount`. The value is the account balance
(`LocalMappedConnector.scala:1183-1199`).

### reset / ledger (owner token)

`GET /obp/v6.0.0/banks/B/accounts/A/owner/transactions?from_date=<yyyy-MM-ddTHH:mm:ss.SSSZ>&sort_direction=ASC&limit=500&offset=0`
(`OBPv6.0.0-getTransactionsForBankAccount`). `reset()` records the transaction ids of the last day as a
baseline and the time; `ledger()` returns transactions from a day before the reset time that are not in
the baseline and have a negative amount, as `{transaction_id, to_name (other_account.holder.name),
to_iban (other_account routing with scheme IBAN), amount (positive), currency, description, at, request_type (details.type)}`.
**UNVERIFIED - check live**: that `other_account.account_routings` shows the IBAN routing of an external
payee through the owner view, and that `details.type` is the request type.

### SCA challenge

`getChallengeThreshold` (`LocalMappedConnector.scala:205-221`): prop `transactionRequests_challenge_threshold_<TYPE>`,
default 1000 (EUR). `getStatus` (`LocalMappedConnector.scala:4958-4970`): amount `<` threshold -> COMPLETED,
else INITIATED with challenges. The glossary entry Transaction-Request-Introduction says the same.
**UNVERIFIED - check live**: the sandbox's actual threshold (check (f), opt-in with `--big`).

## Setup (scripts/obp_setup.py, owner token unless noted)

| Step | Call | Source |
|---|---|---|
| User ids | `GET /obp/v7.0.0/users/current` (owner and agent) | `OBPv7.0.0-getCurrentUser` |
| Own bank | `GET /obp/v7.0.0/my/banks`, else `POST /obp/v7.0.0/my/banks` with body `{}` (or empty) | `api/v7_0_0/Http4s700.scala:352-405`; the body must be empty or `{}`; at most 2 banks per user on the sandbox (resource doc); the creator gets `CanCreateEntitlementAtOneBank` at the new bank |
| Roles | `POST /obp/v7.0.0/users/<owner_id>/entitlements` `{"bank_id": B, "role_name": "CanCreateAccount"}` and `CanCreateHistoricalTransactionAtBank`; 409 OBP-30216 means already granted | `Http4s700.scala:578-620` |
| Accounts | `GET /obp/v2.0.0/my/banks/B/accounts` (reuse by label), else `POST /obp/v7.0.0/banks/B/accounts` `{"label": "Leash demo", "product_code": "LEASH", "balance": {"currency": "EUR", "amount": "0"}}`; same for "Leash funding" | `Http4s700.scala:5126` (`createAccountV700`): role CanCreateAccount required, balance must be 0, the holder gets the owner view |
| Funding | `POST /obp/v4.0.0/banks/B/management/historical/transactions` `{"from_account_id": <funding>, "to_account_id": <demo>, "value": {"currency": "EUR", "amount": "5000.00"}, "description": ..., "posted": "yyyy-MM-ddTHH:mm:ssZ", "completed": same, "type": "SANDBOX_TAN", "charge_policy": "SHARED"}` | `Http4s400.scala:10957-11005`; no balance check on the source account, so "Leash funding" goes negative |
| View | `GET /obp/v5.0.0/banks/B/accounts/A/views`; create `POST /obp/v3.0.0/banks/B/accounts/A/views` `{"name": "_leash_agent", "description": ..., "metadata_view": "_leash_agent", "is_public": false, "which_alias_to_use": "", "hide_metadata_if_alias_used": false, "allowed_actions": [...]}` or reset `PUT /obp/v3.0.0/banks/B/accounts/A/views/_leash_agent` (same body without `name`) | `api/v3_0_0/Http4s300.scala:185-249`: the caller needs `can_create_custom_view` on one of their views, and every action must be one the caller already has (403 SourceViewHasLessPermission); name must start with `_`; on update `metadata_view` must start with `_` |
| Access | `POST /obp/v5.1.0/banks/B/accounts/A/views/owner/account-access/grant` `{"user_id": <agent_id>, "view_id": "_leash_agent"}`, and the same for the owner | `Http4s510.scala:3335-3360`; the source view (`owner`) must allow granting custom views |
| Verify | agent: `GET /obp/v5.1.0/banks/B/accounts/A/views/_leash_agent/balances` | proves the agent's access and the balance permission |

`_leash_agent` permissions (`AGENT_VIEW_PERMISSIONS`):
- `can_add_transaction_request_to_any_account`: needed to create any transaction request through the view
  (`APIUtil.scala:3748-3771`). The source reading planned `..._to_beneficiary`, but on the sandbox the
  view is created through `ManageCustomViews` (`owner` lacks `can_create_custom_view`), a custom view may
  only hold its source view's permissions (OBP-20049), and `ManageCustomViews` has only `..._to_any_account`
  (checked live 2026-12-05). OBP treats both the same: neither restricts the request type (g1).
- `can_see_bank_account_balance`: read the balance through the view (`Http4s510.scala:3644-3646`).
- Not `can_add_counterparty`. There is no limit-editing permission to leave out: none exists in
  `api/constant/constant.scala` (git grep `counterparty_limit` finds nothing there).

## Live sandbox results (2026-12-05, `obp_checks.py --probe-gaps`)

- (c) 10 EUR via `_leash_agent` to a bound counterparty: COMPLETED.
- (d) 70 EUR against `max_single_amount` 60: REJECTED OBP-30268.
- (e) agent adds an outside IBAN as counterparty: REJECTED OBP-30022 (403).
- g2 confirmed: the agent PUT its own counterparty limit to 999 EUR (HTTP 200); the check restored it.
- g3 confirmed: the agent's SEPA request of 70 EUR to the mandate payee COMPLETED past the 60 EUR limit.
- g1 not run: `GET /obp/v2.0.0/my/banks/B/accounts` lists 0 accounts on the sandbox, so the check cannot find
  the 'Leash funding' account (and `obp_setup.py` re-creates accounts on every run).
- Setup changes found live: views are created and granted through `ManageCustomViews`
  (`POST /obp/v5.1.0/banks/B/accounts/A/views/ManageCustomViews/target-views`, `.../account-access/grant`).

## Gaps (what the bank does not enforce), probed by `obp_checks.py --probe-gaps`

All three follow from the source; the probe reports GAP if the agent succeeds, CLOSED if OBP refuses.

- **g1, any request type through the agent view.** `checkAuthorisationToCreateTransactionRequest`
  (`APIUtil.scala:3748-3771`) only asks whether the view has `can_add_transaction_request_to_beneficiary`
  (or `..._to_any_account`); it does not look at the request type. With the agent's token,
  `_leash_agent` can create ACCOUNT requests to any OBP account (`LocalMappedConnectorInternal.scala:1047-1071`
  only checks the target account exists) and FREE_FORM requests too. "COUNTERPARTY requests only" is
  enforced by Leash's fixed executor, not by OBP.
- **g2, the agent can rewrite its own limits.** The limit endpoints (`Http4s510.scala:3696-3725` create,
  3754-3778 update, 3898-3910 delete) check no view permission: only that the caller has access to the
  view in the URL. The agent has access to `_leash_agent`, so with its own token it can PUT (raise) or
  DELETE (remove) the limits of every mandate counterparty. DELETE is not probed.
- **g3, SEPA through the agent view skips limits.** SEPA resolves the IBAN to any counterparty of the
  account with that secondary IBAN and records no counterparty id, so no limit is checked or counted. The
  agent can pay a mandate payee above `max_single_amount`, or any IBAN the owner has paid before, with SEPA.

Consequence for the demo: the "bank" setting holds only while the agent never holds an OBP token and the
executor only sends COUNTERPARTY requests, as SPEC.md says. Say so on stage rather than claiming the view
alone confines the agent.

## UNVERIFIED - check live

Status after the live run of 2026-12-05: 5 confirmed (check (c) completed); 8 confirmed for g2 and g3, g1 not
run; 2 answered differently (the owner view lacks `can_create_custom_view`, so the view is created and granted
through `ManageCustomViews`, see Setup). The others are still as written.

1. Self-service bank creation is enabled (`self_service_bank_creation.limit > 0`) and `GET /my/banks`
   lists the bank. The resource doc text says "up to 2 bank(s)", which is rendered from the prop.
2. The sandbox system view `owner` has `can_create_custom_view`, `can_grant_access_to_custom_views` and the
   three `_leash_agent` permissions (needed for view creation and grants).
3. Granting a view a user already has answers 2xx (setup re-runs). The script accepts an error that says
   "already".
4. `which_alias_to_use: ""` is accepted on view create and update (source: `views/system/ViewDefinition.scala`
   (git) lines 91-99 treat it as "no alias").
5. A counterparty with primary scheme `EXTERNAL_IBAN`, empty bank routing and secondary `IBAN` is accepted
   and paid (check (c)).
6. `other_account.account_routings` in the transactions list shows the IBAN of an external payee; else
   `ledger()` returns `to_iban: ""`.
7. The challenge threshold is 1000 EUR on the sandbox (check (f)).
8. The three gaps g1, g2, g3.
9. The historical transaction is accepted with type `SANDBOX_TAN` from a zero-balance account.
