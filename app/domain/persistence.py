"""Turn a computed decision into one atomic evaluation/trace/event record."""

import copy
import hashlib
import uuid

from app.auth import Actor
from app.errors import Problem

from .facts import EvaluationRequest
from .rule_sets import canonical
from .storage import EvaluationRepository, EvaluationWrite


def decision_digest(result: dict) -> str:
    values = {
        key: result[key]
        for key in (
            "milestoneId",
            "contractId",
            "decision",
            "reasonCode",
            "ruleId",
            "milestoneStatus",
        )
    }
    values.update(
        {
            "payableVnd": result["amounts"]["payableVnd"],
            "penaltyVnd": result["amounts"]["penaltyVnd"],
            "evidence": result["facts"]["evidence"],
        }
    )
    if "evaluationId" in result:
        values["evaluationId"] = result["evaluationId"]
    return hashlib.sha256(canonical(values)).hexdigest()


def organization(who: Actor) -> str:
    if not isinstance(who.organization_id, str) or not who.organization_id.strip():
        raise Problem(403, "PERMISSION_DENIED")
    return who.organization_id


def persist_evaluation(
    draft: dict,
    body: EvaluationRequest,
    who: Actor,
    request_id: str,
    repository: EvaluationRepository,
) -> dict:
    owner = organization(who)
    result = copy.deepcopy(draft)
    result["evaluationId"] = str(uuid.uuid4())
    result["persisted"] = True
    result["reproducibility"]["decisionSha256"] = decision_digest(result)
    actor = {"id": who.id, "role": who.role, "organizationId": owner}
    event = {
        "id": str(uuid.uuid4()),
        "type": "decision.made",
        "version": 1,
        "occurredAt": result["evaluatedAt"],
        "source": "decision",
        "organizationId": owner,
        "subject": {"resource": "evaluations", "id": result["evaluationId"]},
        "actor": actor,
        "requestId": request_id,
        "data": {
            "milestoneId": result["milestoneId"],
            "evaluationId": result["evaluationId"],
            "decision": result["decision"],
            "payableVnd": result["amounts"]["payableVnd"],
            "penaltyVnd": result["amounts"]["penaltyVnd"],
            "ruleSetVersion": result["reproducibility"]["ruleSet"]["version"],
            "factsSha256": result["reproducibility"]["factsSha256"],
            "decisionSha256": result["reproducibility"]["decisionSha256"],
            # Party ids are not declared notification user ids in SCW_MILESTONE_FACTS_V1.
            "recipientIds": [],
        },
    }
    return repository.persist(
        EvaluationWrite(result, body.model_dump(by_alias=True, exclude_unset=True), owner, actor),
        event,
    )
