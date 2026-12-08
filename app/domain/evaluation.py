"""Adapt a complete fact bundle to the pure engine; no persistence or callbacks."""

import hashlib
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

from app.config import settings
from app.errors import Problem
from engine import confidence_scores, evaluate, load_policy
from engine.pack import Pack
from engine.pipeline import resolve_policy
from engine.schedule import normalize_timestamp

from .facts import EvaluationRequest
from .rule_sets import RuleScope, RuleSetStore, RuleSetUnavailable, canonical

PROFILE = "WORKFLOW"


def _vnd(value: str) -> str:
    return value.lstrip("0") or "0"


def _flag(value: bool) -> str:
    return "TRUE" if value else "FALSE"


def validate_facts(body: EvaluationRequest, maximum: int) -> None:
    issues = []

    def invalid(field):
        issues.append({"field": field, "code": "INVALID_VALUE"})

    def index(rows, field):
        ids = {}
        for position, row in enumerate(rows):
            if row.id in ids:
                invalid(f"{field}.{position}.id")
            ids[row.id] = row
        return ids

    parties = index(body.parties, "parties")
    own_events = index(body.events, "events")
    references = index(body.referencedEvents, "referencedEvents")
    for pos, row in enumerate(body.referencedEvents):
        if row.id in own_events:
            invalid(f"referencedEvents.{pos}.id")
    all_events = {**own_events, **references}
    for side, kind in (("buyerId", "BUYER"), ("supplierId", "SUPPLIER")):
        party = parties.get(getattr(body.contract, side))
        if party is None or party.type != kind:
            invalid(f"contract.{side}")
    for pos, row in enumerate(body.parties):
        if row.parentId and row.parentId not in parties:
            invalid(f"parties.{pos}.parentId")
    for field, rows in (("events", body.events), ("referencedEvents", body.referencedEvents)):
        for pos, row in enumerate(rows):
            if row.contractId != body.contract.id:
                invalid(f"{field}.{pos}.contractId")
            if field == "events" and row.milestoneId != body.milestone.id:
                invalid(f"{field}.{pos}.milestoneId")
            if row.actorPartyId not in parties:
                invalid(f"{field}.{pos}.actorPartyId")
            if row.referenceEventId and row.referenceEventId not in all_events:
                invalid(f"{field}.{pos}.referenceEventId")
    for pos, event_id in enumerate(body.voidedEventIds):
        if event_id not in own_events:
            invalid(f"voidedEventIds.{pos}")
    # Compare digit strings first, including values larger than Python's integer parse limit.
    limit = str(maximum)
    for field, value in (
        ("contract.valueVnd", body.contract.valueVnd),
        ("milestone.plannedVnd", body.milestone.plannedVnd),
    ):
        normalized = value.lstrip("0") or "0"
        if len(normalized) > len(limit) or (len(normalized) == len(limit) and normalized > limit):
            invalid(field)
    principal = body.milestone.plannedVnd.lstrip("0") or "0"
    contract_value = body.contract.valueVnd.lstrip("0") or "0"
    if len(principal) > len(contract_value) or (
        len(principal) == len(contract_value) and principal > contract_value
    ):
        invalid("milestone.plannedVnd")
    if issues:
        raise Problem(422, "INVALID_FACTS", issues)


def event_row(event):
    return {
        "event_id": event.id,
        "contract_id": event.contractId,
        "milestone_id": event.milestoneId,
        "event_timestamp": normalize_timestamp(event.occurredAt),
        "event_type": event.type,
        "event_status": event.status,
        "actor_party_id": event.actorPartyId,
        "document_id": event.documentId,
        "reference_event_id": event.referenceEventId,
    }


def pack_facts(body: EvaluationRequest, rules: RuleScope) -> Pack:
    contract, milestone = body.contract, body.milestone
    contract_row = {
        "contract_id": contract.id,
        "contract_value_vnd_mn": _vnd(contract.valueVnd),
        "signing_date": contract.signedOn,
        "auto_release_allowed": _flag(contract.autoReleaseAllowed),
        "buyer_id": contract.buyerId,
        "supplier_id": contract.supplierId,
    }
    milestone_row = {
        "milestone_id": milestone.id,
        "contract_id": contract.id,
        "milestone_sequence": str(milestone.sequence),
        "milestone_type": milestone.type,
        "release_rule_code": milestone.ruleScope,
        "due_date": milestone.due,
        "payment_percent": milestone.percent,
        "planned_payment_vnd_mn": _vnd(milestone.plannedVnd),
        "condition_logic": milestone.conditionLogic,
        "required_event_types": ";".join(milestone.requiredEvents),
        "required_condition": milestone.requiredCondition,
        "invoice_required": _flag(milestone.invoiceRequired),
        "approval_required": _flag(milestone.approvalRequired),
        "required_approval_quorum": str(milestone.approvalQuorum),
        "required_approval_roles": ";".join(milestone.approvalRoles),
        "hold_on_open_dispute": _flag(milestone.holdOnOpenDispute),
        "late_penalty_applicable": _flag(milestone.latePenalty),
        "grace_period_days": str(milestone.graceDays),
        "penalty_rate_pct_per_day": milestone.penaltyRatePct,
        "max_penalty_pct": milestone.maxPenaltyPct,
    }
    parties = [
        {
            "party_id": party.id,
            "party_type": party.type,
            "parent_party_id": party.parentId,
            "allowed_event_types": ";".join(party.allowedEventTypes),
            "approval_role": party.approvalRole,
            "approval_limit_vnd_mn": party.approvalLimitVnd,
            "can_approve_payment": _flag(party.canApprovePayment),
            "status": party.status,
        }
        for party in body.parties
    ]
    pack = Pack([contract_row], parties, [milestone_row], map(event_row, body.events), rules.rules)
    # Referenced events are lookup-only, even if their milestone id matches the current one.
    for event in body.referencedEvents:
        pack.event_by_id[event.id] = event_row(event)
    return pack


def engine_build() -> str:
    directory = Path(__file__).resolve().parents[2] / "engine"
    files = sorted(
        [
            *directory.glob("*.py"),
            *directory.glob("policy/*.json"),
            directory / "rule_language.json",
        ]
    )
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(directory).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def evaluate_bundle(body: EvaluationRequest, store: RuleSetStore) -> dict:
    maximum = settings().max_contract_vnd
    if maximum <= 0:
        raise Problem(503, "CONFIGURATION_INVALID")
    validate_facts(body, maximum)
    try:
        scope = store.resolve(
            body.ruleSet.id,
            body.ruleSet.version,
            body.milestone.ruleScope,
            body.ruleSet.sha256,
            body.milestone.type,
        )
    except RuleSetUnavailable as exc:
        raise Problem(422, exc.code, [{"field": exc.field, "code": "INVALID_VALUE"}]) from exc
    if scope.milestone_type != body.milestone.type:
        raise Problem(422, "INVALID_FACTS", [{"field": "milestone.type", "code": "INVALID_VALUE"}])
    pack = pack_facts(body, scope)
    options = {
        "profile": PROFILE,
        "max_contract_vnd": maximum,
        "voided": frozenset(body.voidedEventIds),
    }
    result = evaluate(pack, body.milestone.id, explain=True, **options)
    scores = confidence_scores(pack, {body.milestone.id: result}, evaluate, **options)
    score, factors = scores[body.milestone.id]
    policy = resolve_policy(load_policy(), PROFILE)
    facts_body = body.model_dump(by_alias=True, exclude_unset=True)
    facts_body.pop("dryRun", None)
    facts_sha = hashlib.sha256(canonical(facts_body)).hexdigest()
    amounts = {
        "plannedVnd": _vnd(body.milestone.plannedVnd),
        "payableVnd": str(int(result["payable"])),
        "penaltyVnd": str(int(result["penalty"])),
    }
    # The source output names stay internal; the external contract keeps its camelCase names.
    fact_names = {
        "requiredEventCount": "required_event_count",
        "validRequiredEventCount": "valid_required_event_count",
        "openDispute": "open_dispute",
        "openDisputeIds": "open_dispute_ids",
        "validRejectionCount": "valid_rejection_count",
        "approvalRequired": "approval_required",
        "validApprovalCount": "valid_approval_count",
        "completedAt": "completion_ts",
        "daysLate": "days_late",
        "conditionsMet": "conditions_met",
        "missingConditions": "missing_conditions",
    }
    facts = {
        key: result[key]
        for key in (
            "evidence",
            "missing",
            "unauthorized",
            "duplicates",
            "unrelated",
            "voided",
            "quorum",
            "issues",
            "notes",
            "warnings",
        )
    }
    facts.update({external: result[internal] for external, internal in fact_names.items()})
    raw = Fraction(result["raw_penalty"])
    response = {
        "dryRun": body.dryRun,
        "persisted": False,
        "milestoneId": body.milestone.id,
        "contractId": body.contract.id,
        "evaluatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "decision": result["decision"],
        "paysOut": policy.pays(result["decision"]),
        "reasonCode": result["reason_code"],
        "ruleId": result["rule_id"],
        "milestoneStatus": result["status"],
        "selection": result["selection"],
        "amounts": amounts,
        "facts": facts,
        "confidence": {"score": score, "factors": factors},
        "trace": {
            "rules": [
                {"ruleId": rule_id, "outcome": outcome}
                for rule_id, outcome in result["explanation"]["trail"]
            ],
            "variables": result["explanation"]["variables"],
            "penalty": {"exact": f"{raw.numerator}/{raw.denominator}"},
        },
        "reproducibility": {
            "factsSha256": facts_sha,
            "ruleSet": {"id": scope.id, "version": scope.version, "sha256": scope.sha256},
            "policy": {
                "id": policy.id,
                "version": policy.version,
                "hash": policy.hash,
                "switches": list(policy.switches_applied),
            },
            "engine": {"specVersion": "1.2", "build": engine_build()},
        },
    }
    decision_facts = {
        "milestoneId": response["milestoneId"],
        "contractId": response["contractId"],
        "decision": response["decision"],
        "reasonCode": response["reasonCode"],
        "ruleId": response["ruleId"],
        "milestoneStatus": response["milestoneStatus"],
        "payableVnd": amounts["payableVnd"],
        "penaltyVnd": amounts["penaltyVnd"],
        "evidence": result["evidence"],
    }
    response["reproducibility"]["decisionSha256"] = hashlib.sha256(
        canonical(decision_facts)
    ).hexdigest()
    if result.get("legalWarning"):
        response["legalWarning"] = True
    return response
