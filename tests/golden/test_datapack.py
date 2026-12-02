"""External public-label regression; raw dataset rows never enter the repository.

D2 deliberately changes the monetary quantum from 10,000 to one VND. Non-money
labels remain golden; penalty/payable expectations apply the mandated D2 boundary
independently with integer division, using the labelled days-late value.
"""

import copy
import os
from fractions import Fraction
from pathlib import Path

import pytest

from app.config import Settings
from engine import check_invariants, compare_samples, evaluate, evaluate_all
from engine.confidence import confidence_scores
from engine.pack import Pack


@pytest.fixture(scope="module")
def datapack():
    directory = os.environ.get("DATAPACK_DIR")
    if not directory:
        pytest.skip("DATAPACK_DIR is not set; external Data Pack golden tests are optional")
    path = Path(directory)
    assert path.is_dir(), "DATAPACK_DIR must point to an existing extracted Data Pack root"
    return Pack.load(path)


@pytest.fixture(scope="module")
def results(datapack):
    return evaluate_all(datapack, max_contract_vnd=Settings().max_contract_vnd, explain=True)


def test_public_golden_labels_keep_all_non_money_cells_and_apply_d2(datapack, results):
    labelled = copy.copy(datapack)
    labelled.decisions = copy.deepcopy(datapack.decisions)
    assert labelled.decisions, "The external pack must contain its public decision sample"
    for label in labelled.decisions:
        if label["expected_decision"] != "PENALTY":
            continue
        milestone = datapack.milestones[label["milestone_id"]]
        principal = int(milestone["planned_payment_vnd_mn"])
        raw = (
            min(
                int(label["days_late_after_grace"])
                * Fraction(milestone["penalty_rate_pct_per_day"]),
                Fraction(milestone["max_penalty_pct"]),
            )
            * principal
            / 100
        )
        # Independent integer HALF_UP, no call into the engine amount implementation.
        penalty = (2 * raw.numerator + raw.denominator) // (2 * raw.denominator)
        label["penalty_amount_vnd_mn"] = str(penalty)
        label["payable_amount_vnd_mn"] = str(max(0, principal - penalty))
    matched, mismatches = compare_samples(labelled, results)
    assert mismatches == []
    assert matched == len(labelled.decisions)


def test_every_external_milestone_obeys_output_and_confidence_invariants(datapack, results):
    assert set(results) == set(datapack.milestones)
    assert check_invariants(datapack, results) == []
    scores = confidence_scores(
        datapack, results, evaluate, max_contract_vnd=Settings().max_contract_vnd
    )
    assert set(scores) == set(results)
    assert all(0 <= Fraction(score) <= 1 for score, _ in scores.values())
