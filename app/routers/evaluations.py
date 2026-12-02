"""Authenticated, stateless POST /evaluations; persistence is deferred to stage 3."""

from functools import lru_cache

from fastapi import APIRouter, Depends, Request

from app.auth import Actor, require
from app.domain.evaluation import evaluate_bundle
from app.domain.facts import EvaluationRequest
from app.domain.rule_sets import FileRuleSetStore, RuleSetStore
from app.main import ok

router = APIRouter(prefix="/api/v1", tags=["evaluations"])
evaluate_permission = require("engine:evaluate")


@lru_cache(maxsize=1)
def rule_set_store() -> FileRuleSetStore:
    return FileRuleSetStore()


@router.post(
    "/evaluations",
    operation_id="evaluateMilestone",
    openapi_extra={"x-permission": "engine:evaluate"},
)
def evaluate_milestone(
    body: EvaluationRequest,
    request: Request,
    who: Actor = Depends(evaluate_permission),
    store: RuleSetStore = Depends(rule_set_store),
):
    return ok(request, evaluate_bundle(body, store))
