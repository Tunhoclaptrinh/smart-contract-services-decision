"""Authenticated evaluations and organization-scoped decision queries."""

import hashlib
import hmac
import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth import Actor, require
from app.domain.evaluation import evaluate_bundle
from app.domain.facts import EvaluationRequest
from app.domain.notifications import select_notification_recipient_ids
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


class InternalMember(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    userId: str
    side: Literal["BUYER", "SUPPLIER"]
    milestones: list[Annotated[int, Field(strict=True, ge=1)]] | None

    @field_validator("userId")
    @classmethod
    def nonempty_user_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("userId must be non-empty")
        return value


class InternalNotification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    members: list[InternalMember]


class InternalEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    facts: EvaluationRequest
    notification: InternalNotification


def require_execution_key(
    supplied: str | None = Header(default=None, alias="x-execution-key"),
) -> None:
    configured = os.environ.get("EXECUTION_DECISION_KEY")
    if configured is None or len(configured) < 32:
        raise Problem(503, "CONFIGURATION_INVALID")
    if supplied is None or len(supplied) < 32:
        raise Problem(403, "PERMISSION_DENIED")
    supplied_hash = hashlib.sha256(supplied.encode()).digest()
    configured_hash = hashlib.sha256(configured.encode()).digest()
    if not hmac.compare_digest(supplied_hash, configured_hash):
        raise Problem(403, "PERMISSION_DENIED")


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


@router.post(
    "/internal/execution/evaluations",
    operation_id="evaluateInternalExecutionMilestone",
    openapi_extra={"x-internal": True},
)
def evaluate_internal_execution_milestone(
    body: InternalEvaluationRequest,
    request: Request,
    _: None = Depends(require_execution_key),
    store: RuleSetStore = Depends(rule_set_store),
    repository: EvaluationRepository = Depends(evaluation_repository),
):
    facts = body.facts
    recipient_ids = select_notification_recipient_ids(
        [member.model_dump() for member in body.notification.members], facts.milestone.sequence
    )
    actor = Actor(
        "service:execution", "", "", "SERVICE", facts.contract.buyerId, None, ("engine:evaluate",)
    )
    try:
        result = evaluate_bundle(facts, store)
        if not facts.dryRun:
            result = persist_evaluation(
                result,
                facts,
                actor,
                request.state.request_id,
                repository,
                recipient_ids=recipient_ids,
            )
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
