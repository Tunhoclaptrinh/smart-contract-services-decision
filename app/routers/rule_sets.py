"""Rule catalog routes; publishing and the event are one repository transaction."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.auth import Actor, require
from app.domain.persistence import organization
from app.domain.rule_management import PublishInput, RuleSetInput, validate_scopes
from app.domain.runtime import evaluation_repository
from app.domain.storage import (
    DecisionRepository,
    RuleVersionConflict,
    RuleVersionNotFound,
    StorageUnavailable,
)
from app.errors import Problem
from app.main import ok

router = APIRouter(tags=["rule-sets"])
read_permission = require("engine:read")
write_permission = require("engine:datasets")


def conflict(exc: RuleVersionConflict) -> Problem:
    return Problem(409, "RULE_VERSION_IMMUTABLE" if exc.published else "RULE_SET_VERSION_EXISTS")


@router.get(
    "/rule-sets", operation_id="listRuleSets", openapi_extra={"x-permission": "engine:read"}
)
def list_rule_sets(
    request: Request,
    who: Actor = Depends(read_permission),
    repository: DecisionRepository = Depends(evaluation_repository),
):
    try:
        return ok(request, repository.list_rules())
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc


@router.post(
    "/rule-sets", operation_id="createRuleSet", openapi_extra={"x-permission": "engine:datasets"}
)
def create_rule_set(
    body: RuleSetInput,
    request: Request,
    who: Actor = Depends(write_permission),
    repository: DecisionRepository = Depends(evaluation_repository),
):
    organization(who)
    row = body.draft()
    try:
        return ok(request, repository.create_rule(row))
    except RuleVersionConflict as exc:
        raise conflict(exc) from exc
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc


@router.post(
    "/rule-sets/{id}/publish",
    operation_id="publishRuleSet",
    openapi_extra={"x-permission": "engine:datasets"},
)
def publish_rule_set(
    id: Annotated[str, Path(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:-]+$")],
    body: PublishInput,
    request: Request,
    who: Actor = Depends(write_permission),
    repository: DecisionRepository = Depends(evaluation_repository),
):
    event = {
        "id": str(uuid.uuid4()),
        "type": "rule_set.published",
        "version": 1,
        "occurredAt": datetime.now(UTC).isoformat(),
        "source": "decision",
        "organizationId": organization(who),
        "subject": {"resource": "rule-sets", "id": id},
        "actor": {"id": who.id, "role": who.role, "organizationId": who.organization_id},
        "requestId": request.state.request_id,
        "data": {"ruleSetId": id, "version": body.version},
    }
    try:
        result = repository.publish_rule(
            id, body.version, lambda scopes: validate_scopes(scopes, publishing=True), event
        )
        return ok(request, result)
    except RuleVersionNotFound as exc:
        raise Problem(422, "RULE_SET_NOT_FOUND") from exc
    except RuleVersionConflict as exc:
        raise conflict(exc) from exc
    except StorageUnavailable as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE") from exc
