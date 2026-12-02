"""BTL-2026-v1 changes on handwritten facts; no external dataset is committed."""

import copy
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest
import test_engine_stages as stages
from test_engine_stages import CONTRACT, MILESTONE, PARTIES, event

from app.config import Settings
from engine import (
    checks,
    confidence_score,
    confidence_scores,
    evaluate,
    evaluate_all,
    expressions,
    safety,
    schedule,
    trace,
)
from engine.pack import Pack
from engine.policy import load_policy
from engine.vnd import from_million, round_money, split_planned_vnd, whole_vnd


def make_pack(*, milestone=None, rows=None, contract=None, scope=None):
    milestone = {**MILESTONE, "planned_payment_vnd_mn": "1000000", **(milestone or {})}
    contract = {**CONTRACT, "contract_value_vnd_mn": "1000000", **(contract or {})}
    if rows is None:
        rows = stages.PipelineTests().complete_events()
    rules = [
        dict(row, release_rule_code=milestone["release_rule_code"], active="TRUE")
        for row in (scope or stages.PipelineTests.scope())
    ]
    return Pack([contract], PARTIES.values(), [milestone], rows, rules)


def run(pack, **kwargs):
    return evaluate(
        pack, "M1", max_contract_vnd=Settings().max_contract_vnd, explain=True, **kwargs
    )


def test_split_floors_each_allocation_and_preserves_the_contract_total():
    assert split_planned_vnd("101", ["33.33", "33.33", "33.34"]) == [33, 33, 35]
    assert split_planned_vnd("900000000", ["25", "25", "50"]) == [225000000, 225000000, 450000000]


def test_split_pays_a_single_vnd_only_in_the_last_milestone():
    assert split_planned_vnd("1", ["50", "50"]) == [0, 1]
    assert split_planned_vnd("0", ["100"]) == [0]
    with pytest.raises(ValueError, match="PAYMENT_SPLIT_INVALID"):
        split_planned_vnd("10", ["40", "59.99"])


@pytest.mark.parametrize("planned,expected", [("500", 1), ("499", 0), ("1500", 2)])
def test_penalty_is_half_up_once_at_the_whole_vnd_boundary(planned, expected):
    pack = make_pack(
        milestone={"planned_payment_vnd_mn": planned},
        rows=stages.PipelineTests().complete_events(accepted="2026-01-16T10:00:00+07:00"),
    )
    result = run(pack)
    assert result["decision"] == "PENALTY"
    assert result["penalty"] == expected
    assert result["payable"] == int(planned) - expected
    assert result["penalty"].as_tuple().exponent == 0


def test_amount_arithmetic_uses_integer_ratios_even_with_low_decimal_precision():
    with localcontext() as ctx:
        ctx.prec = 3
        value = expressions.evaluate_expr("1 / 3 * 3 * 99999999999", {}, exact=True)
        assert value == Fraction(99999999999)
        assert round_money(value) == Decimal("99999999999")
        assert split_planned_vnd("99999999999", ["33.33", "66.67"]) == [33329999999, 66670000000]


def test_penalty_cap_can_exceed_the_principal_but_payable_cannot_be_negative():
    pack = make_pack(
        milestone={"max_penalty_pct": "120", "penalty_rate_pct_per_day": "120"},
        rows=stages.PipelineTests().complete_events(accepted="2026-01-16T10:00:00+07:00"),
    )
    result = run(pack)
    assert (result["decision"], result["penalty"], result["payable"]) == ("PENALTY", 1200000, 0)


@pytest.mark.parametrize(
    "condition",
    [
        "BOGUS",
        "EVENT:NOT_AN_EVENT",
        "APPROVAL_QUORUM:NaN",
        "APPROVAL_QUORUM:1.5",
        "APPROVAL_QUORUM:-1",
        "NO_OPEN_DISPUTE:yes",
        "EVENT:DELIVERY OR TRUE",
        "",
        None,
    ],
)
def test_invalid_condition_holds_without_throwing_or_paying(condition):
    result = run(make_pack(milestone={"required_condition": condition}))
    assert (result["decision"], result["reason_code"], result["payable"]) == (
        "HOLD",
        "CONDITION_INVALID",
        0,
    )
    assert "CONDITION_INVALID" in result["issues"]
    assert result["selection"] == "STRUCTURE_FALLBACK"


def test_valid_condition_and_actual_evidence_still_release():
    pack = make_pack()
    result = run(pack)
    assert result["decision"] == "RELEASE"
    assert result["missing_conditions"] == []
    assert checks.check_invariants(pack, {"M1": result}) == []


def test_d3_even_an_incorrectly_paying_else_cannot_pay():
    scope = stages.PipelineTests.scope()
    scope[-1] = dict(scope[-1], decision="RELEASE", payable_amount_formula="planned_payment_vnd_mn")
    result = run(make_pack(milestone={"required_condition": "EVENT:"}, scope=scope))
    assert (result["decision"], result["reason_code"], result["payable"], result["penalty"]) == (
        "HOLD",
        "CONDITION_INVALID",
        0,
        0,
    )


@pytest.mark.parametrize("condition", ["APPROVAL_QUORUM:NaN", None])
def test_d3_trace_and_output_checks_accept_the_explicit_fail_closed_reason(condition):
    pack = make_pack(milestone={"required_condition": condition})
    result = run(pack)
    assert trace.condition_tokens(load_policy(), "APPROVAL_QUORUM:NaN", {}, 2, False) == (
        [],
        ["APPROVAL_QUORUM:NaN"],
    )
    assert checks.check_invariants(pack, {"M1": result}) == []


def test_timezone_calendar_day_changes_at_vietnamese_midnight():
    assert schedule.completion_date("2026-01-10T17:00:00Z") == date(2026, 1, 11)
    assert schedule.completion_date("2026-01-10T16:59:59Z") == date(2026, 1, 10)
    assert schedule.completion_date("2026-01-11T00:00:00") == date(2026, 1, 11)


def test_same_instants_with_different_offsets_produce_identical_results():
    first = stages.PipelineTests().complete_events(accepted="2026-01-15T17:00:00Z")
    second = stages.PipelineTests().complete_events(accepted="2026-01-16T00:00:00+07:00")
    a, b = run(make_pack(rows=first)), run(make_pack(rows=second))
    assert a == b
    assert a["days_late"] == 1


def test_equivalent_timestamp_formats_deduplicate_in_chronological_order():
    rows = stages.PipelineTests().complete_events()
    rows += [
        event("E3", "DELIVERY", "S1", "2026-01-02T23:00:00Z", document_id="proof"),
        event("E4", "DELIVERY", "S1", "2026-01-03T06:00:00+07:00", document_id="proof"),
    ]
    assert run(make_pack(rows=rows))["duplicates"] == [("E4", "E3")]


def test_as_of_and_grace_period_are_calendar_based():
    pack = make_pack(rows=stages.PipelineTests().complete_events(accepted="2026-01-15T16:59:59Z"))
    assert run(pack)["days_late"] == 0
    assert run(pack, as_of="2026-01-15T16:59:58Z")["decision"] == "HOLD"


def test_technical_ceiling_defaults_to_100_billion_and_is_configurable(monkeypatch):
    monkeypatch.delenv("MAX_CONTRACT_VND", raising=False)
    assert Settings().max_contract_vnd == 100_000_000_000
    pack = make_pack(contract={"contract_value_vnd_mn": "100000000000"})
    assert run(pack)["decision"] == "RELEASE"
    monkeypatch.setenv("MAX_CONTRACT_VND", "99999999999")
    with pytest.raises(ValueError, match="CONTRACT_VALUE_EXCEEDS_TECHNICAL_LIMIT"):
        run(pack)


def test_technical_ceiling_is_inclusive_and_uses_no_float():
    pack = make_pack(contract={"contract_value_vnd_mn": "100000000001"})
    with pytest.raises(ValueError, match="CONTRACT_VALUE_EXCEEDS_TECHNICAL_LIMIT"):
        run(pack)
    for invalid in [True, 1.0, "1.1", "1e11", "-1"]:
        with pytest.raises(ValueError, match="INVALID_VND"):
            whole_vnd(invalid)


def test_planned_amount_limits_each_payment_even_below_the_contract_ceiling():
    scope = stages.PipelineTests.scope()
    scope[-2] = dict(scope[-2], payable_amount_formula="planned_payment_vnd_mn + 1")
    result = run(make_pack(scope=scope))
    assert result["selection"] == "AMOUNT_GUARD_FALLBACK"
    assert (result["decision"], result["payable"]) == ("HOLD", 0)


def test_planned_amount_cannot_exceed_contract_value():
    with pytest.raises(ValueError, match="PLANNED_EXCEEDS_CONTRACT_VALUE"):
        run(make_pack(contract={"contract_value_vnd_mn": "999999"}))


@pytest.mark.parametrize("cap", ["0", "7.99", "8.00"])
def test_legal_warning_is_absent_at_or_below_eight_percent(cap):
    result = run(make_pack(milestone={"max_penalty_pct": cap}))
    assert result["decision"] == "RELEASE"
    assert "legalWarning" not in result


@pytest.mark.parametrize("cap", ["8.0001", "9", "120"])
def test_higher_contractual_penalty_caps_warn_without_replacing_the_terms(cap):
    pack = make_pack(
        milestone={"max_penalty_pct": cap, "penalty_rate_pct_per_day": "12"},
        rows=stages.PipelineTests().complete_events(accepted="2026-01-16T00:00:00+07:00"),
    )
    result = run(pack)
    assert result["decision"] == "PENALTY"
    assert result["legalWarning"] is True
    assert result["penalty"] == round_money(min(Fraction(cap), Fraction(12)) * 10000)


def test_confidence_remains_explanatory_and_does_not_change_the_decision():
    pack = make_pack()
    results = evaluate_all(pack, max_contract_vnd=Settings().max_contract_vnd)
    before = copy.deepcopy(results)
    scores = confidence_scores(
        pack, results, evaluate, max_contract_vnd=Settings().max_contract_vnd
    )
    assert 0 <= Decimal(scores["M1"][0]) <= 1
    assert results == before
    assert confidence_score(run(pack))[0] == "1.00"


def test_static_rule_safety_and_expression_sandbox_are_retained():
    assert safety.check_rules(make_pack().rules)["safe"]
    with pytest.raises(expressions.ExpressionError):
        expressions.evaluate_expr("__import__('os').system('false')", {})


def test_no_network_or_database_is_needed_and_inputs_stay_unchanged(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Engine must not call a network or database")

    import socket

    from app import db

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(db, "ping", forbidden)
    pack = make_pack()
    before = copy.deepcopy((pack.events, pack.contracts, pack.milestones))
    assert run(pack)["decision"] == "RELEASE"
    assert before == (pack.events, pack.contracts, pack.milestones)


def test_external_million_conversion_is_exact_and_only_for_data_loading():
    assert from_million("0.000001") == 1
    assert from_million("900") == 900_000_000
    with pytest.raises(ValueError, match="INVALID_VND"):
        from_million("0.0000001")


def test_missing_internal_condition_is_also_fail_closed():
    pack = make_pack()
    del pack.milestones["M1"]["required_condition"]
    result = run(pack)
    assert (result["decision"], result["reason_code"], result["payable"]) == (
        "HOLD",
        "CONDITION_INVALID",
        0,
    )
    assert checks.check_invariants(pack, {"M1": result}) == []


@pytest.mark.parametrize("failure", ["condition", "formula"])
def test_uncomputable_rule_holds_with_a_failed_trace_instead_of_crashing(failure):
    scope = stages.PipelineTests.scope()
    if failure == "condition":
        scope[0] = dict(scope[0], condition_expression="planned_payment_vnd_mn / 0 > 0")
    else:
        scope[-2] = dict(scope[-2], payable_amount_formula="planned_payment_vnd_mn / 0")
    result = run(make_pack(scope=scope))
    assert result["decision"] == "HOLD"
    assert result["payable"] == 0
    assert result["selection"] == "RULE_ERROR_FALLBACK"
    assert any(outcome == "FAILED" for _, outcome in result["explanation"]["trail"])
