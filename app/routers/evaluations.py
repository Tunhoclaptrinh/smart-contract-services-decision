"""Authenticated evaluations and organization-scoped decision queries."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.auth import Actor, require
from app.domain.evaluation import evaluate_bundle
from app.domain.facts import EvaluationRequest
from app.domain.persistence import organization, persist_evaluation
from app.domain.rule_sets import DatabaseRuleSetStore, RuleSetStore
from app.domain.runtime import evaluation_repository, lifespan, runtime_for
from app.domain.storage import DecisionNotFound, EvaluationRepository, StorageUnavailable
from app.errors import Problem
from app.main import ok

from .rule_sets import router as rule_sets_router

router = APIRouter(prefix="/api/v1", tags=["evaluations"], lifespan=lifespan)
evaluate_permission = require("engine:evaluate")
read_permission = require("engine:read")


def rule_set_store(request: Request) -> DatabaseRuleSetStore:
    return runtime_for(request.app).rule_sets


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
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    try:
        result = evaluate_bundle(body, store)
        if not body.dryRun:
            result = persist_evaluation(result, body, who, request.state.request_id, repository)
    except DecisionNotFound as exc:
        raise Problem(404, "DECISION_NOT_FOUND") from exc
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
    return ok(request, result)


@router.get(
    "/decisions/{milestoneId}",
    operation_id="getLatestDecision",
    openapi_extra={"x-permission": "engine:read"},
)
def latest_decision(
    milestoneId: str,
    request: Request,
    who: Actor = Depends(read_permission),
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    try:
        result = repository.latest(milestoneId, organization(who))
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
    if result is None:
        raise Problem(404, "DECISION_NOT_FOUND")
    return ok(request, result)


@router.get(
    "/decisions/{milestoneId}/trace",
    operation_id="getLatestDecisionTrace",
    openapi_extra={"x-permission": "engine:read"},
)
def latest_decision_trace(
    milestoneId: str,
    request: Request,
    who: Actor = Depends(read_permission),
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    try:
        result = repository.latest_trace(milestoneId, organization(who))
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
    if result is None:
        raise Problem(404, "DECISION_NOT_FOUND")
    return ok(request, result)


@router.get(
    "/evaluations/{evaluationId}",
    operation_id="getEvaluationById",
    openapi_extra={"x-permission": "engine:read"},
)
def evaluation_by_id(
    evaluationId: UUID,
    request: Request,
    who: Actor = Depends(read_permission),
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    try:
        result = repository.evaluation_by_id(str(evaluationId), organization(who))
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
    if result is None:
        raise Problem(404, "DECISION_NOT_FOUND")
    return ok(request, result)


@router.get(
    "/evaluations/{evaluationId}/trace",
    operation_id="getEvaluationTraceById",
    openapi_extra={"x-permission": "engine:read"},
)
def evaluation_trace_by_id(
    evaluationId: UUID,
    request: Request,
    who: Actor = Depends(read_permission),
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    try:
        trace = repository.trace_by_id(str(evaluationId), organization(who))
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
    if trace is None:
        raise Problem(404, "DECISION_NOT_FOUND")
    return ok(request, {**trace, "evaluationId": str(evaluationId)})


router.include_router(rule_sets_router)
