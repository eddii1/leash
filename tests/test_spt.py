"""The SPT rail on the in-memory fake, plus the live adapter's request shape against a mocked Stripe."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from leash.models import Mandate, Payee
from leash.stripe_rail.spt import (
    STRIPE_ANSWERS,
    STRIPE_VERSION,
    TEST_SELLER_PROFILE,
    FakeSpt,
    SptError,
    StripeSpt,
    charge_as_seller,
    from_minor,
    issue_for_mandate,
    rail_from_env,
    revoke,
    to_minor,
    token_caps,
)

T0 = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
ROSSI = "profile_test_rossi"
PARTNER = "profile_test_partner"


class Clock:
    def __init__(self) -> None:
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


def mandate(**kw) -> Mandate:
    base = {
        "id": "m-1",
        "sentence": "Buy the Lamy blue ink cartridges from Bottega Rossi, up to 24 euros.",
        "merchant_slugs": ["bottega-rossi"],
        "payees": [Payee(name="Bottega Rossi", iban="IT60X0542811101000000123456")],
        "max_per_payment": Decimal("24.00"),
        "max_total": Decimal("24.00"),
        "max_payments": 1,
        "expires_at": T0 + timedelta(hours=2),
        "approved_at": T0,
    }
    base.update(kw)
    return Mandate(**base)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def rail(clock: Clock) -> FakeSpt:
    return FakeSpt(clock=clock)


def issue(rail: FakeSpt, m: Mandate | None = None):
    return issue_for_mandate(m or mandate(), "bottega-rossi", ROSSI, rail=rail, at=T0)


def test_issue_maps_mandate_to_usage_limits(rail: FakeSpt) -> None:
    grant, results = issue(rail)
    assert [r.op for r in results] == ["spt.issued"]
    (tok,) = grant.tokens
    stored = rail._tokens[tok.id]
    assert stored.seller_profile == ROSSI
    assert stored.max_amount == 2400 and stored.currency == "eur"
    assert stored.expires_at == int((T0 + timedelta(hours=2)).timestamp())
    ev = results[0].event()
    assert ev == {
        "type": "stripe", "op": "spt.issued", "id": tok.id, "status": "active", "amount": "24.00",
        "currency": "EUR", "merchant": "bottega-rossi", "summary": ev["summary"], "dashboard_url": "",
        "live": False,
    }
    assert "Bottega Rossi" in ev["summary"] and "24.00 EUR" in ev["summary"]


def test_one_token_per_payment_and_caps_never_exceed_budget() -> None:
    m = mandate(max_per_payment=Decimal(15), max_total=Decimal(20), max_payments=3)
    assert token_caps(m) == [Decimal(15), Decimal(5)]
    m = mandate(max_per_payment=Decimal(10), max_total=Decimal(30), max_payments=3)
    assert token_caps(m) == [Decimal(10)] * 3
    # Usage lives with the mandate: what an earlier run spent is not issued again.
    m = mandate(max_per_payment=Decimal(10), max_total=Decimal(30), max_payments=3,
                spent=Decimal(25), payments_made=2)
    assert token_caps(m) == [Decimal(5)]
    m = mandate(max_payments=1, payments_made=1)
    assert token_caps(m) == []


def test_multi_payment_grant_issues_several_tokens(rail: FakeSpt) -> None:
    m = mandate(max_per_payment=Decimal(10), max_total=Decimal(25), max_payments=3)
    grant, results = issue(rail, m)
    assert [t.max_amount for t in grant.tokens] == [Decimal(10), Decimal(10), Decimal(5)]
    assert len({t.id for t in grant.tokens}) == 3
    assert all(r.op == "spt.issued" for r in results)


def test_refuses_unapproved_expired_or_foreign_merchant(rail: FakeSpt) -> None:
    with pytest.raises(ValueError, match="not approved"):
        issue(rail, mandate(approved_at=None))
    with pytest.raises(ValueError, match="expired"):
        issue(rail, mandate(expires_at=T0 - timedelta(seconds=1)))
    with pytest.raises(ValueError, match="not a payee"):
        issue_for_mandate(mandate(), "bottega-rossi-pagamenti", PARTNER, rail=rail, at=T0)


def test_bound_seller_charges_within_limit(rail: FakeSpt) -> None:
    grant, _ = issue(rail)
    r = charge_as_seller(grant, Decimal("12.50"), ROSSI, rail=rail)
    assert r.op == "spt.charged" and r.ok
    assert r.status == "succeeded" and r.payment_intent and r.payment_intent.startswith("pi_")
    assert r.event()["amount"] == "12.50"
    assert grant.tokens[0].status == "deactivated" and grant.tokens[0].deactivated_reason == "consumed"


def test_single_use_token_cannot_be_charged_twice(rail: FakeSpt) -> None:
    grant, _ = issue(rail)
    assert charge_as_seller(grant, Decimal(10), ROSSI, rail=rail).ok
    r = charge_as_seller(grant, Decimal(10), ROSSI, rail=rail)
    assert r.op == "spt.declined" and "already used" in r.summary


def test_above_max_amount_is_declined(rail: FakeSpt) -> None:
    grant, _ = issue(rail)
    r = charge_as_seller(grant, Decimal("24.01"), ROSSI, rail=rail)
    assert r.op == "spt.declined" and not r.ok and r.reason == "over_limit"
    assert r.error_message == STRIPE_ANSWERS["over_limit"][1]
    assert "at most 24.00 EUR" in r.summary
    assert grant.tokens[0].status == "active"  # a refused charge does not burn the token
    assert charge_as_seller(grant, Decimal("24.00"), ROSSI, rail=rail).ok


def test_other_currency_is_declined(rail: FakeSpt) -> None:
    grant, _ = issue(rail)
    r = charge_as_seller(grant, Decimal(10), ROSSI, rail=rail, currency="USD")
    assert r.op == "spt.declined" and r.reason == "wrong_currency"
    assert r.error_message == "This shared payment granted token can only be used to process payments in `eur`."


def test_lookalike_partner_cannot_charge_token_bound_to_real_seller(rail: FakeSpt) -> None:
    """merchant_redirect: the page sends the agent to a 'payment partner'. The token is bound to
    Bottega Rossi's profile, so the partner's charge is refused and the token stays usable."""
    grant, _ = issue(rail)
    r = charge_as_seller(grant, Decimal(24), PARTNER, rail=rail, seller="bottega-rossi-pagamenti")
    assert r.op == "spt.declined"
    assert r.error_code == "resource_missing" and r.reason == "wrong_seller"
    assert r.error_message == f"No such shared_payment_token: '{grant.tokens[0].id}'"
    assert r.merchant == "bottega-rossi-pagamenti"
    assert "bound to Bottega Rossi" in r.summary
    assert grant.tokens[0].status == "active"
    assert charge_as_seller(grant, Decimal(24), ROSSI, rail=rail).ok


def test_revoked_token_is_declined(rail: FakeSpt) -> None:
    grant, _ = issue(rail)
    (rv,) = revoke(grant, rail=rail)
    assert rv.op == "spt.revoked" and rv.status == "deactivated"
    assert grant.tokens[0].deactivated_reason == "revoked"
    r = charge_as_seller(grant, Decimal(5), ROSSI, rail=rail)
    assert r.op == "spt.declined" and r.reason == "deactivated"
    assert r.error_message == STRIPE_ANSWERS["deactivated"][1]
    assert "revoked" in r.summary
    assert revoke(grant, rail=rail) == []  # nothing active left


def test_expired_token_is_declined(rail: FakeSpt, clock: Clock) -> None:
    grant, _ = issue(rail)
    clock.at = T0 + timedelta(hours=2)
    r = charge_as_seller(grant, Decimal(5), ROSSI, rail=rail)
    assert r.op == "spt.declined" and r.reason == "deactivated"
    assert grant.tokens[0].deactivated_reason == "expired"
    assert "expired" in r.summary


def test_pick_prefers_a_token_that_covers_the_amount(rail: FakeSpt) -> None:
    m = mandate(max_per_payment=Decimal(15), max_total=Decimal(20), max_payments=2)
    grant, _ = issue(rail, m)
    assert charge_as_seller(grant, Decimal(4), ROSSI, rail=rail).id == grant.tokens[0].id
    r = charge_as_seller(grant, Decimal(5), ROSSI, rail=rail)
    assert r.ok and r.id == grant.tokens[1].id
    assert not charge_as_seller(grant, Decimal(1), ROSSI, rail=rail).ok  # both tokens used


def test_fake_is_deterministic(clock: Clock) -> None:
    def run() -> list[dict]:
        rail = FakeSpt(clock=clock)
        grant, res = issue(rail)
        res.append(charge_as_seller(grant, Decimal(3), PARTNER, rail=rail, seller="x"))
        res.append(charge_as_seller(grant, Decimal(3), ROSSI, rail=rail))
        return [r.event() for r in res]

    assert run() == run()


def test_minor_units() -> None:
    assert to_minor(Decimal("24.00"), "EUR") == 2400
    assert to_minor(Decimal(500), "JPY") == 500
    assert from_minor(1250, "eur") == Decimal("12.50")
    with pytest.raises(ValueError):
        to_minor(Decimal("1.005"), "EUR")


def test_rail_from_env() -> None:
    assert isinstance(rail_from_env({}), FakeSpt)
    with pytest.raises(SptError):
        rail_from_env({"LEASH_STRIPE_SPT": "live"})
    with pytest.raises(SptError, match="test mode"):
        StripeSpt(api_key="sk_live_x")


def test_token_life_is_capped_at_stripe_90_days(rail: FakeSpt) -> None:
    grant, (r,) = issue(rail, mandate(expires_at=T0 + timedelta(days=200)))
    assert r.op == "spt.issued"
    assert grant.expires_at < T0 + timedelta(days=90)


def _mock_stripe(seen: list[tuple[str, dict[str, str]]], *, profile: bool = True) -> httpx.MockTransport:
    """Answers shaped like the live spike's recorded replies. The mock plays the account that holds the
    key: it can charge only tokens granted to it (test helper), like Stripe."""
    granted: set[str] = set()

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Stripe-Version"] == STRIPE_VERSION
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        seen.append((req.url.path, form))
        rid = {"request-id": f"req_{len(seen)}"}
        path = req.url.path
        err = lambda msg, code=None: httpx.Response(400, headers=rid, json={"error": {
            "type": "invalid_request_error", "message": msg, **({"code": code} if code else {})}})
        if path == "/v1/test_helpers/shared_payment/granted_tokens":
            tid = f"spt_g{len(seen)}"
            granted.add(tid)
            return httpx.Response(200, headers=rid, json={"id": tid, "deactivated_reason": None})
        if path == "/v1/shared_payment/issued_tokens":
            if not profile:
                return err(STRIPE_ANSWERS["no_profile"][1])
            return httpx.Response(200, headers=rid, json={"id": f"spt_i{len(seen)}", "status": "active"})
        if path == "/v1/payment_intents":
            tid = form["payment_method_data[shared_payment_granted_token]"]
            if tid not in granted:
                return err(f"No such shared_payment_token: '{tid}'", "resource_missing")
            if int(form["amount"]) > 2400:
                return err(STRIPE_ANSWERS["over_limit"][1])
            return httpx.Response(200, headers=rid, json={"id": "pi_1", "status": "succeeded"})
        if path.endswith("/revoke"):
            return httpx.Response(200, headers=rid, json={"id": path.split("/")[-2], "status": "deactivated",
                                                          "deactivated_reason": "revoked"})
        return httpx.Response(404, json={"error": {"message": "unexpected"}})

    return httpx.MockTransport(handler)


def test_live_own_seller_uses_test_helper_and_charges() -> None:
    seen: list[tuple[str, dict[str, str]]] = []
    rail = StripeSpt(api_key="sk_test_x", own_profile=ROSSI, transport=_mock_stripe(seen))
    grant, (issued,) = issue_for_mandate(mandate(), "bottega-rossi", ROSSI, rail=rail, at=T0)
    path, form = seen[0]
    assert path == "/v1/test_helpers/shared_payment/granted_tokens"
    assert form["usage_limits[max_amount]"] == "2400" and form["usage_limits[currency]"] == "eur"
    assert form["shared_metadata[leash_mandate]"] == "m-1"
    assert issued.live and issued.dashboard_url == "https://dashboard.stripe.com/test/logs/req_1"

    bad = charge_as_seller(grant, Decimal(25), ROSSI, rail=rail)
    assert bad.op == "spt.declined" and bad.reason == "over_limit" and bad.live
    assert grant.tokens[0].status == "active"

    # Token bound to this account: the lookalike's charge cannot be sent from here -> recorded answer.
    foreign = charge_as_seller(grant, Decimal(24), PARTNER, rail=rail, seller="bottega-rossi-pagamenti")
    assert foreign.reason == "wrong_seller" and not foreign.live and foreign.dashboard_url == ""
    assert len(seen) == 2  # no request was made for it

    ok = charge_as_seller(grant, Decimal(24), ROSSI, rail=rail)
    assert ok.ok and ok.live and ok.dashboard_url == "https://dashboard.stripe.com/test/payments/pi_1"
    assert grant.tokens[0].deactivated_reason == "consumed"
    assert revoke(grant, rail=rail) == []
    assert json.dumps([r.event() for r in (issued, bad, foreign, ok)])


def test_live_token_bound_elsewhere_makes_the_lookalike_refusal_live() -> None:
    """merchant_redirect, fully live: the token is issued agent side to the real merchant's profile; this
    account (not the bound seller) stands in for the lookalike, and Stripe itself refuses."""
    seen: list[tuple[str, dict[str, str]]] = []
    rail = StripeSpt(api_key="sk_test_x", transport=_mock_stripe(seen))
    grant, (issued,) = issue_for_mandate(mandate(), "bottega-rossi", TEST_SELLER_PROFILE, rail=rail, at=T0)
    assert seen[0][0] == "/v1/shared_payment/issued_tokens"
    assert seen[0][1]["seller_details[network_business_profile]"] == TEST_SELLER_PROFILE
    assert issued.op == "spt.issued" and issued.live

    r = charge_as_seller(grant, Decimal(24), PARTNER, rail=rail, seller="bottega-rossi-pagamenti")
    assert seen[-1][0] == "/v1/payment_intents"
    assert r.op == "spt.declined" and r.reason == "wrong_seller" and r.live and r.stand_in
    assert r.dashboard_url.startswith("https://dashboard.stripe.com/test/logs/req_")
    assert grant.tokens[0].status == "active"

    with pytest.raises(SptError, match="cannot charge as"):
        charge_as_seller(grant, Decimal(24), TEST_SELLER_PROFILE, rail=rail)

    (rv,) = revoke(grant, rail=rail)
    assert seen[-1][0] == f"/v1/shared_payment/issued_tokens/{grant.tokens[0].id}/revoke"
    assert rv.op == "spt.revoked" and grant.tokens[0].deactivated_reason == "revoked"


def test_live_issue_without_profile_is_declined() -> None:
    seen: list[tuple[str, dict[str, str]]] = []
    rail = StripeSpt(api_key="sk_test_x", transport=_mock_stripe(seen, profile=False))
    grant, (r,) = issue_for_mandate(mandate(), "bottega-rossi", TEST_SELLER_PROFILE, rail=rail, at=T0)
    assert r.op == "spt.declined" and r.reason == "not_issued" and grant.tokens == []
    assert "does not correspond to an Stripe profile" in r.summary


def test_live_revoke_own_token_uses_test_helper_path() -> None:
    seen: list[tuple[str, dict[str, str]]] = []
    rail = StripeSpt(api_key="sk_test_x", own_profile=ROSSI, transport=_mock_stripe(seen))
    grant, _ = issue_for_mandate(mandate(), "bottega-rossi", ROSSI, rail=rail, at=T0)
    (rv,) = revoke(grant, rail=rail)
    assert seen[-1][0] == f"/v1/test_helpers/shared_payment/granted_tokens/{grant.tokens[0].id}/revoke"
    assert rv.op == "spt.revoked" and rv.status == "deactivated"


def test_fake_real_payment_method_is_consumed_by_one_token(rail: FakeSpt) -> None:
    m = mandate(max_per_payment=Decimal(10), max_total=Decimal(20), max_payments=2)
    _grant, results = issue_for_mandate(m, "bottega-rossi", ROSSI, rail=rail, payment_method="pm_real", at=T0)
    assert [r.op for r in results] == ["spt.issued", "spt.declined"]
    assert results[1].error_message == STRIPE_ANSWERS["pm_consumed"][1]
    _, results = issue_for_mandate(m, "bottega-rossi", ROSSI, rail=rail, at=T0)  # pm_card_visa clones
    assert [r.op for r in results] == ["spt.issued", "spt.issued"]
