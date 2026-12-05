"""OBP error codes the simulator reproduces, verbatim prefixes from OBP-API source
(obp-api/src/main/scala/code/api/util/ErrorMessages.scala, sandbox commit 2325cc59, read 2026-12-04).
Details: docs/obp.md."""

# A COUNTERPARTY transaction request that breaks a counterparty limit (the real text goes on to name the
# limit and the numbers).
COUNTERPARTY_LIMIT = "OBP-30268"
# A view without a needed permission; here can_add_counterparty (HTTP 403).
NO_VIEW_PERMISSION = "OBP-30022"
# A counterparty id that does not exist for this account.
COUNTERPARTY_NOT_FOUND = "OBP-30017"
# The view has neither transaction-request permission. Not request-type specific.
INSUFFICIENT_AUTHORISATION = "OBP-40002"

MESSAGES = {
    COUNTERPARTY_LIMIT: "OBP-30268: Counterparty Limit Validation Error.",
    NO_VIEW_PERMISSION: "OBP-30022: The current view does not have the permission: can_add_counterparty. "
                        "Please use a view with that permission or add the permission to this view.",
    COUNTERPARTY_NOT_FOUND: "OBP-30017: Counterparty not found. Please specify a valid value for COUNTERPARTY_ID.",
    INSUFFICIENT_AUTHORISATION: "OBP-40002: Insufficient authorisation to create TransactionRequest.",
}
