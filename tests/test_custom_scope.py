"""Only genuinely new milestone types may reuse unambiguous common release rules."""

import copy

import pytest

from app.domain.rule_sets import DatabaseRuleSetStore, FileRuleSetStore, RuleSetUnavailable
from app.domain.storage import MemoryEvaluationRepository


@pytest.fixture(params=["file", "database"])
def store(request):
    seed = FileRuleSetStore()
    if request.param == "file":
        return seed
    repo = MemoryEvaluationRepository()
    repo.seed_rules(seed.seed_rows())
    result = DatabaseRuleSetStore(repo)
    result.preload()
    return result


def test_new_type_keeps_original_release_hash_and_does_not_modify_known_scopes(store):
    original = store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:DELIVERY")
    custom = store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:CUSTOM", original.sha256, "CUSTOM")
    assert custom.sha256 == original.sha256
    assert [rule["rule_id"] for rule in custom.rules] == [
        f"R_GOODS_STD:CUSTOM:B{priority}" for priority in range(10, 90, 10)
    ]
    assert store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:DELIVERY") == original


def test_known_type_with_a_missing_scope_still_fails(store):
    with pytest.raises(RuleSetUnavailable, match="RULE_SCOPE_NOT_FOUND"):
        store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:WRONG", "", "DELIVERY")


def test_common_rules_do_not_bypass_the_pinned_hash(store):
    with pytest.raises(RuleSetUnavailable, match="RULE_SET_HASH_MISMATCH"):
        store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:CUSTOM", "0" * 64, "CUSTOM")


def test_different_scope_rules_fail_closed_instead_of_guessing():
    row = copy.deepcopy(FileRuleSetStore().seed_rows()[0])
    row["scopes"]["R_GOODS_STD:DELIVERY"]["rules"][0]["condition_expression"] = "ELSE"
    repo = MemoryEvaluationRepository()
    repo.seed_rules([row])
    with pytest.raises(RuleSetUnavailable, match="RULE_SCOPE_NOT_FOUND"):
        DatabaseRuleSetStore(repo).resolve(
            "R_GOODS_STD", "1.0.0", "R_GOODS_STD:CUSTOM", "", "CUSTOM"
        )
