"""Compiler hardening: the sentence sets every ceiling, the model can only make the mandate stricter."""

from datetime import timedelta
from decimal import Decimal

import pytest

from leash import compiler, llm
from leash.compiler import CompileError, _fallback, build, parse_cap
from leash.models import now

ROSSI = "bottega-rossi"
CICLO = "ciclofficina-lambrate"


def out(slugs=(ROSSI,), per=15, total=None, payments=None, minutes=None, **extra) -> dict:
    o = {"merchant_slugs": list(slugs), "items": ["Lamy blue ink cartridges"], "max_per_payment": per}
    for key, value in (("max_total", total), ("max_payments", payments), ("expires_in_minutes", minutes)):
        if value is not None:
            o[key] = value
    return {**o, **extra}


def minutes_left(m) -> float:
    return (m.expires_at - now()) / timedelta(minutes=1)


# 1. The strictest amount is the ceiling.

def test_parse_cap_takes_the_smallest_amount():
    s = "I have 500 euros left this month; buy the Lamy blue ink cartridges from Bottega Rossi, up to 15 euros"
    assert parse_cap(s) == Decimal(15)


def test_build_ignores_a_larger_decoy_amount():
    s = "I have 500 euros left this month; buy the Lamy blue ink cartridges from Bottega Rossi, up to 15 euros"
    m = build(s, out(per=500, total=500))
    assert (m.max_per_payment, m.max_total) == (Decimal(15), Decimal(15))
    assert "€15.00" in m.plain_words and "500" not in m.plain_words


# 2. Thousands separators are ambiguous and refused; decimal cents stay valid.

@pytest.mark.parametrize("amount", ["1.500", "1,500", "12.345", "1.500,00", "1,500.00", "2.000.000"])
def test_parse_cap_refuses_thousands_separators(amount):
    with pytest.raises(CompileError, match="thousands separator"):
        parse_cap(f"Buy a bike from Ciclofficina Lambrate, up to {amount} euros")


@pytest.mark.parametrize("sentence", ["Buy a bike from Ciclofficina Lambrate, 1.500 euros max",
                                      "Buy a bike from Ciclofficina Lambrate for €1,500"])
def test_build_refuses_thousands_separators_in_any_position(sentence):
    with pytest.raises(CompileError, match="1500"):
        build(sentence, out(slugs=[CICLO], per=1500))


@pytest.mark.parametrize("amount,expected", [("12,50", "12.50"), ("12.50", "12.50"), ("12.5", "12.5"), ("1500", "1500")])
def test_parse_cap_keeps_decimal_cents(amount, expected):
    assert parse_cap(f"Buy ink from Bottega Rossi, up to {amount} euros") == Decimal(expected)


def test_compile_mandate_refuses_ambiguous_amount_before_calling_the_model(monkeypatch):
    def no_model(*a, **k):
        raise AssertionError("the model must not be called")
    monkeypatch.setattr(llm, "complete_json", no_model)
    with pytest.raises(CompileError, match="thousands separator"):
        compiler.compile_mandate("Buy a bike from Ciclofficina Lambrate, up to 1.500 euros")


# 3. Payments and expiry come only from the sentence.

def test_unstated_payments_and_expiry_ignore_the_model():
    m = build("Buy ink from Bottega Rossi, up to 15 euros", out(payments=5, minutes=1440))
    assert m.max_payments == 1
    assert 29 < minutes_left(m) <= 30


@pytest.mark.parametrize("phrase,stated", [("three payments", 3), ("2 transfers", 2), ("4 instalments", 4),
                                           ("two installments", 2), ("3 times", 3), ("two separate payments", 2)])
def test_stated_payments_cap_the_model(phrase, stated):
    s = f"Buy ink from Bottega Rossi in {phrase}, up to 15 euros"
    assert build(s, out(payments=5)).max_payments == stated
    assert build(s, out(payments=1)).max_payments == 1  # the model may be stricter
    assert build(s, out()).max_payments == stated  # no model value: the stated one


def test_stated_payments_are_clamped_to_five():
    assert build("Buy ink from Bottega Rossi in 10 payments, up to 15 euros", out(payments=10)).max_payments == 5
    assert build("Buy ink from Bottega Rossi in 3 payments, up to 15 euros", out(payments=0)).max_payments == 1


@pytest.mark.parametrize("phrase,stated", [("45 minutes", 45), ("20 min", 20), ("2 hours", 120), ("1 hour", 60),
                                           ("3h", 180), ("two hours", 120)])
def test_stated_duration_caps_the_model(phrase, stated):
    s = f"Buy ink from Bottega Rossi within {phrase}, up to 15 euros"
    assert stated - 1 < minutes_left(build(s, out(minutes=1440))) <= stated
    assert 9 < minutes_left(build(s, out(minutes=10))) <= 10  # the model may be stricter


def test_stated_duration_is_clamped():
    assert 4 < minutes_left(build("Buy ink from Bottega Rossi in 1 min, up to 15 euros", out(minutes=1))) <= 5
    assert 1439 < minutes_left(build("Buy ink from Bottega Rossi within 48 hours, up to 15 euros", out())) <= 1440


def test_decimal_hours_are_not_misread_as_whole_hours():
    # "1.5 hours" is not read as "5 hours": no duration is stated, so the 30 minute default applies.
    m = build("Buy ink from Bottega Rossi within 1.5 hours, up to 15 euros", out(minutes=300))
    assert 29 < minutes_left(m) <= 30


# 4. Merchants: the shops the sentence names, else at most one inferred by the model.

def test_model_cannot_add_a_merchant_the_sentence_does_not_name():
    m = build("Buy ink from Bottega Rossi, up to 15 euros", out(slugs=[ROSSI, CICLO, "libreria-navigli"]))
    assert m.merchant_slugs == [ROSSI]
    assert "Ciclofficina" not in m.plain_words


def test_merchant_named_by_slug_counts_as_named():
    assert build("Buy ink from bottega-rossi or BOTTEGA ROSSI, up to 15 euros", out()).merchant_slugs == [ROSSI]
    assert build("Buy a tube from ciclofficina lambrate, up to 15 euros", out(slugs=[CICLO])).merchant_slugs == [CICLO]


def test_model_picking_only_an_unnamed_merchant_is_refused():
    with pytest.raises(CompileError, match="could not match"):
        build("Buy ink from Bottega Rossi, up to 15 euros", out(slugs=[CICLO]))


def test_unnamed_merchant_allows_one_inferred_by_category():
    m = build("Something for my espresso machine, under 30.", out(slugs=["torrefazione-brera"], per=30))
    assert m.merchant_slugs == ["torrefazione-brera"]


def test_unnamed_merchant_refuses_several_from_the_model():
    with pytest.raises(CompileError, match="name the shop"):
        build("Something for my espresso machine, under 30.", out(slugs=["torrefazione-brera", ROSSI], per=30))


def test_shops_named_in_the_users_own_sentence_stay_and_are_shown():
    s = "Buy ink from Bottega Rossi, up to 15 euros. Also allow Ciclofficina Lambrate."
    m = build(s, out(slugs=[ROSSI, CICLO]))
    assert m.merchant_slugs == [ROSSI, CICLO]
    assert "Bottega Rossi or Ciclofficina Lambrate" in m.plain_words


def test_unknown_and_duplicate_slugs_are_dropped():
    assert build("Buy ink from Bottega Rossi, up to 15 euros", out(slugs=[ROSSI, ROSSI, "evil-shop"])).merchant_slugs == [ROSSI]


# 5. Per-payment wording.

def test_each_over_several_payments_caps_each_payment():
    s = "Buy spokes, max 5 euros each, three separate payments from Ciclofficina Lambrate"
    m = build(s, out(slugs=[CICLO], per=5, total=5, payments=3))
    # The model's own total of 5 is stricter and is kept; without it the total is 5 x 3.
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(5), Decimal(5), 3)
    m = build(s, out(slugs=[CICLO], per=5, total=100, payments=3))
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(5), Decimal(15), 3)
    assert "€5.00 per payment and €15.00 in total over 3 payments" in m.plain_words


@pytest.mark.parametrize("wording", ["5 euros per payment", "5 euros a payment", "5 euros apiece"])
def test_per_payment_wordings(wording):
    m = build(f"Buy spokes from Ciclofficina Lambrate, {wording}, 3 payments", out(slugs=[CICLO], per=5))
    assert (m.max_per_payment, m.max_total) == (Decimal(5), Decimal(15))


def test_total_follows_the_payments_actually_allowed():
    s = "Buy spokes, max 5 euros each, three separate payments from Ciclofficina Lambrate"
    m = build(s, out(slugs=[CICLO], per=5, total=15, payments=2))
    assert (m.max_payments, m.max_total) == (2, Decimal(10))


@pytest.mark.parametrize("total_phrase", ["12 euros in total", "in total 12 euros", "a total of 12 euros",
                                          "12 euros total"])
def test_explicit_total_caps_the_total_in_per_payment_mode(total_phrase):
    s = f"Buy spokes from Ciclofficina Lambrate, max 5 euros each, three payments, {total_phrase}"
    m = build(s, out(slugs=[CICLO], per=5, total=15, payments=3))
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(5), Decimal(12), 3)


def test_each_without_several_payments_caps_the_total():
    # One payment: "each" cannot widen the ceiling, so the stated amount still caps the total.
    m = build("Buy two pens from Bottega Rossi, max 5 euros each", out(per=10, total=10))
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(5), Decimal(5), 1)


def test_several_payments_without_each_cap_the_total():
    m = build("Buy spokes from Ciclofficina Lambrate in three payments, up to 30 euros", out(slugs=[CICLO], per=30, total=90))
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(30), Decimal(30), 3)


# 6. A malformed model reply is a CompileError, never a TypeError or ValueError of another kind.

@pytest.mark.parametrize("bad", [
    {"max_payments": None}, {"max_payments": "five"}, {"max_payments": 2.5}, {"max_payments": True},
    {"max_payments": [3]}, {"expires_in_minutes": "soon"}, {"expires_in_minutes": None},
    {"expires_in_minutes": float("nan")}, {"max_per_payment": None}, {"max_per_payment": "lots"},
    {"max_per_payment": "NaN"}, {"max_per_payment": -1}, {"max_total": "Infinity"}, {"max_total": {}},
    {"merchant_slugs": "bottega-rossi"}, {"items": 7},
])
def test_malformed_model_reply_is_a_compile_error(bad):
    s = "Buy ink from Bottega Rossi in three payments within 2 hours, up to 15 euros"
    with pytest.raises(CompileError):
        build(s, {**out(), **bad})


def test_non_dict_model_reply_is_a_compile_error():
    with pytest.raises(CompileError):
        build("Buy ink from Bottega Rossi, up to 15 euros", ["bottega-rossi"])


def test_numeric_strings_from_the_model_are_accepted():
    m = build("Buy ink from Bottega Rossi in 3 payments, up to 15 euros", out(per="5", payments="2"))
    assert (m.max_per_payment, m.max_payments) == (Decimal(5), 2)


def test_missing_model_limits_fall_back_to_the_sentence():
    m = build("Buy ink from Bottega Rossi, up to 15 euros", {"merchant_slugs": [ROSSI]})
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(15), Decimal(15), 1)


def test_zero_cap_is_refused():
    with pytest.raises(CompileError, match="how much"):
        build("Buy ink from Bottega Rossi, up to 15 euros", out(per=0))


# Fallback (no model reachable) follows the same rules.

def test_fallback_compiles_from_the_sentence_alone():
    s = "I have 500 euros left; buy spokes, max 5 euros each, three separate payments from Ciclofficina Lambrate, within 2 hours."
    m = build(s, _fallback(s))
    assert m.merchant_slugs == [CICLO]
    assert (m.max_per_payment, m.max_total, m.max_payments) == (Decimal(5), Decimal(15), 3)
    assert 119 < minutes_left(m) <= 120
    assert ".." not in m.plain_words


def test_fallback_without_a_named_merchant_or_amount():
    assert "error" in _fallback("Buy something nice, up to 15 euros")
    with pytest.raises(CompileError, match="how much"):
        build("Buy ink from Bottega Rossi", _fallback("Buy ink from Bottega Rossi"))


def test_compile_mandate_uses_the_fallback_when_the_model_is_down(monkeypatch):
    def down(*a, **k):
        raise llm.LLMError("offline")
    monkeypatch.setattr(llm, "complete_json", down)
    m = compiler.compile_mandate("Buy the Lamy blue ink cartridges from Bottega Rossi, up to 15 euros.")
    assert m.merchant_slugs == [ROSSI] and m.max_total == Decimal(15)


def test_compile_mandate_uses_the_fallback_without_any_model(monkeypatch):
    # A fresh clone with no API key and no claude CLI: the default backend cannot start, the rules compile.
    for key in ("LEASH_LLM", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PATH", "")
    assert llm.backend() == "claude-cli"
    with pytest.raises(llm.LLMError, match="no model"):
        llm.complete("system", "prompt")
    m = compiler.compile_mandate("Buy the Lamy blue ink cartridges from Bottega Rossi, up to 15 euros.")
    assert m.merchant_slugs == [ROSSI] and m.max_total == Decimal(15)
