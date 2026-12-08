"""HTTP contract on handwritten facts, real RS256 authentication and the real engine."""

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from test_template import keys as keys
from test_template import token

from app.domain.rule_sets import FileRuleSetStore, canonical
from app.main import create_app


@pytest.fixture()
def facts():
    return {
        "schema": "SCW_MILESTONE_FACTS_V1",
        "ruleSet": {"id": "R_GOODS_STD", "version": "1.0.0"},
        "contract": {
            "id": "C1",
            "valueVnd": "500",
            "signedOn": "2026-01-01",
            "autoReleaseAllowed": False,
            "buyerId": "B1",
            "supplierId": "S1",
        },
        "milestone": {
            "id": "M1",
            "sequence": 1,
            "type": "DELIVERY",
            "ruleScope": "R_GOODS_STD:DELIVERY",
            "due": "2026-01-10",
            "percent": "100",
            "plannedVnd": "500",
            "conditionLogic": "ALL",
            "requiredEvents": ["DELIVERY"],
            "requiredCondition": "EVENT:DELIVERY AND NO_OPEN_DISPUTE",
            "invoiceRequired": False,
            "approvalRequired": False,
            "approvalQuorum": 0,
            "approvalRoles": [],
            "holdOnOpenDispute": True,
            "latePenalty": True,
            "graceDays": 5,
            "penaltyRatePct": "0.10",
            "maxPenaltyPct": "8.00",
        },
        "events": [
            {
                "id": "E1",
                "contractId": "C1",
                "milestoneId": "M1",
                "occurredAt": "2026-01-09T10:00:00+07:00",
                "type": "DELIVERY",
                "status": "CONFIRMED",
                "actorPartyId": "S1",
                "documentId": "handwritten-proof",
            }
        ],
        "parties": [
            {
                "id": "B1",
                "type": "BUYER",
                "allowedEventTypes": ["ACCEPTANCE", "DISPUTE"],
                "approvalRole": "NONE",
                "canApprovePayment": False,
                "status": "ACTIVE",
            },
            {
                "id": "S1",
                "type": "SUPPLIER",
                "allowedEventTypes": ["DELIVERY", "INVOICE", "DISPUTE"],
                "approvalRole": "NONE",
                "canApprovePayment": False,
                "status": "ACTIVE",
            },
        ],
    }


@pytest.fixture(scope="module")
def response_schema():
    spec = yaml.safe_load(Path("service/openapi.yaml").read_text())
    return Draft202012Validator(
        {
            "$ref": "#/components/schemas/Envelope",
            "allOf": [
                spec["paths"]["/evaluations"]["post"]["responses"]["200"]["content"][
                    "application/json"
                ]["schema"]
            ],
            "components": spec["components"],
        }
    )


@pytest.fixture()
def api(keys, response_schema):
    with TestClient(create_app()) as client:

        def post(facts, *, role="CONTRACT_OWNER"):
            response = client.post(
                "/api/v1/evaluations",
                json=facts,
                headers={
                    "authorization": f"Bearer {token(keys, role=role)}",
                    "x-request-id": "eval-request",
                },
            )
            if response.status_code == 200:
                response_schema.validate(response.json())
            else:
                assert response.headers["content-type"].startswith("application/problem+json")
                assert response.json()["traceId"] == "eval-request"
            return response

        yield client, post


def test_release_keeps_envelope_amount_names_rules_and_workflow_profile(api, facts):
    response = api[1](facts)
    assert response.status_code == 200, response.text
    assert response.headers["x-request-id"] == "eval-request"
    assert response.json()["requestId"] == "eval-request"
    data = response.json()["data"]
    assert data["decision"] == "RELEASE"
    assert data["amounts"] == {"plannedVnd": "500", "payableVnd": "500", "penaltyVnd": "0"}
    assert data["persisted"] is True and data["dryRun"] is False
    assert "evaluationId" in data
    assert data["reproducibility"]["ruleSet"]["id"] == "R_GOODS_STD"
    assert data["reproducibility"]["ruleSet"]["version"] == "1.0.0"
    assert data["reproducibility"]["policy"]["switches"] == ["strict_resolution"]
    assert data["confidence"] == {"score": "1.00", "factors": []}
    assert data["ruleId"].startswith("R_GOODS_STD:DELIVERY:")
    assert "engineAmounts" not in data["trace"]
    assert len(data["trace"]["rules"]) == 8


def test_penalty_rounds_half_up_once_and_exact_fraction_stays_in_trace(api, facts):
    facts["events"][0]["occurredAt"] = "2026-01-16T00:00:00+07:00"
    data = api[1](facts).json()["data"]
    assert data["decision"] == "PENALTY"
    assert data["amounts"] == {"plannedVnd": "500", "payableVnd": "499", "penaltyVnd": "1"}
    assert data["trace"]["penalty"]["exact"] == "1/2"
    assert "rawPenaltyVnd" not in data and "rawPenaltyVnd" not in data["amounts"]


@pytest.mark.parametrize(
    "condition", ["APPROVAL_QUORUM:NaN", "EVENT:BOGUS", "", "NO_OPEN_DISPUTE:x"]
)
def test_invalid_condition_returns_200_hold_not_5xx(api, facts, condition):
    facts["milestone"]["requiredCondition"] = condition
    response = api[1](facts)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["decision"], data["reasonCode"], data["amounts"]["payableVnd"]) == (
        "HOLD",
        "CONDITION_INVALID",
        "0",
    )


@pytest.mark.parametrize("dry_run", [True, False])
def test_both_modes_remain_stateless_without_database_or_service_calls(
    api, facts, monkeypatch, dry_run
):
    import httpx

    from app import db

    def forbidden(*args, **kwargs):
        raise AssertionError("No DB or service may be called by the evaluation route")

    monkeypatch.setattr(db, "ping", forbidden)
    monkeypatch.setattr(httpx, "get", forbidden)
    facts["dryRun"] = dry_run
    response = api[1](facts)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["dryRun"] is dry_run and data["persisted"] is (not dry_run)
    assert ("evaluationId" in data) is (not dry_run)


def test_fact_hash_uses_canonical_request_without_dry_run_and_decision_hash_replays(api, facts):
    expected = hashlib.sha256(canonical(facts)).hexdigest()
    a = api[1](facts).json()["data"]
    facts["dryRun"] = True
    b = api[1](facts).json()["data"]
    assert a["reproducibility"]["factsSha256"] == b["reproducibility"]["factsSha256"] == expected
    assert a["reproducibility"]["decisionSha256"] != b["reproducibility"]["decisionSha256"]
    assert a["reproducibility"]["engine"]["build"] == b["reproducibility"]["engine"]["build"]
    assert a["trace"] == b["trace"]
    facts["contract"]["autoReleaseAllowed"] = True
    assert api[1](facts).json()["data"]["reproducibility"]["factsSha256"] != expected


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.pop("schema"),
        lambda b: b.update(extra=True),
        lambda b: b["milestone"].update(plannedVnd=500),
        lambda b: b["milestone"].update(plannedVnd=500.5),
        lambda b: b["milestone"].update(graceDays=True),
        lambda b: b["milestone"].update(due="2026-02-30"),
        lambda b: b["events"][0].update(occurredAt="2026-01-09T10:00:00"),
        lambda b: b["events"][0].update(occurredAt="2026-01-09"),
        lambda b: b.update(referencedEvents=None),
        lambda b: b["ruleSet"].update(sha256="invalid"),
        lambda b: b.update(profile="BTC_SUBMISSION"),
    ],
)
def test_invalid_shape_is_a_400_problem_with_field_errors(api, facts, mutate):
    mutate(facts)
    response = api[1](facts)
    assert response.status_code == 400, response.text
    assert response.json()["errors"]


def test_malformed_json_and_authentication_failures_use_the_existing_chassis(api, facts, keys):
    client = api[0]
    bad_json = client.post(
        "/api/v1/evaluations",
        content="{",
        headers={
            "authorization": f"Bearer {token(keys)}",
            "content-type": "application/json",
        },
    )
    assert bad_json.status_code == 400
    no_token = client.post("/api/v1/evaluations", json=facts)
    assert no_token.status_code == 401
    assert no_token.json()["code"] == "AUTHENTICATION_REQUIRED"
    forbidden = api[1](facts, role="SUPPLIER")
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize(
    "mutate,field",
    [
        (lambda b: b["events"][0].update(contractId="other"), "events.0.contractId"),
        (lambda b: b["events"][0].update(milestoneId="other"), "events.0.milestoneId"),
        (lambda b: b["events"][0].update(actorPartyId="unknown"), "events.0.actorPartyId"),
        (lambda b: b["events"][0].update(referenceEventId="unknown"), "events.0.referenceEventId"),
        (lambda b: b["contract"].update(buyerId="unknown"), "contract.buyerId"),
        (lambda b: b["contract"].update(valueVnd="499"), "milestone.plannedVnd"),
        (lambda b: b.update(voidedEventIds=["unknown"]), "voidedEventIds.0"),
    ],
)
def test_inconsistent_facts_are_422_with_exact_field_paths(api, facts, mutate, field):
    mutate(facts)
    response = api[1](facts)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "INVALID_FACTS"
    assert {"field": field, "code": "INVALID_VALUE"} in response.json()["errors"]


@pytest.mark.parametrize(
    "reference,expected",
    [
        ({"id": "default", "version": "1.0.0"}, "RULE_SET_NOT_FOUND"),
        ({"id": "R_GOODS_STD", "version": "missing"}, "RULE_SET_NOT_FOUND"),
        ({"id": "R_GOODS_STD", "version": "1.0.0", "sha256": "0" * 64}, "RULE_SET_HASH_MISMATCH"),
    ],
)
def test_rule_set_resolution_never_substitutes_a_default(api, facts, reference, expected):
    facts["ruleSet"] = reference
    response = api[1](facts)
    assert response.status_code == 422
    assert response.json()["code"] == expected


def test_unknown_scope_and_wrong_type_are_422(api, facts):
    facts["milestone"]["ruleScope"] = "R_GOODS_STD:UNKNOWN"
    assert api[1](facts).json()["code"] == "RULE_SCOPE_NOT_FOUND"
    facts["milestone"]["ruleScope"] = "R_GOODS_STD:DELIVERY"
    facts["milestone"]["type"] = "SIGNING"
    response = api[1](facts)
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "milestone.type"


def test_configured_technical_limit_is_checked_before_evaluation(api, facts, monkeypatch):
    monkeypatch.setenv("MAX_CONTRACT_VND", "499")
    assert api[1](facts).status_code == 422
    monkeypatch.setenv("MAX_CONTRACT_VND", "500")
    assert api[1](facts).status_code == 200
    facts["contract"]["valueVnd"] = "9" * 5000
    assert api[1](facts).status_code == 422


def test_legal_warning_and_fraction_are_returned_without_lowering_contractual_cap(api, facts):
    facts["milestone"].update(maxPenaltyPct="9.00", penaltyRatePct="9.00")
    facts["events"][0]["occurredAt"] = "2026-01-16T00:00:00+07:00"
    data = api[1](facts).json()["data"]
    assert data["legalWarning"] is True
    assert data["decision"] == "PENALTY"
    assert data["amounts"]["penaltyVnd"] == "45"


def support_event(event_id, kind, actor, occurred_at, reference=None, milestone="M1"):
    row = {
        "id": event_id,
        "contractId": "C1",
        "milestoneId": milestone,
        "occurredAt": occurred_at,
        "type": kind,
        "status": "OPEN" if kind == "DISPUTE_OPENED" else "RESOLVED",
        "actorPartyId": actor,
    }
    if reference:
        row["referenceEventId"] = reference
    return row


@pytest.mark.parametrize("resolver,expected", [("B1", "RELEASE"), ("S1", "HOLD")])
def test_workflow_profile_only_accepts_buyer_side_dispute_resolution(
    api, facts, resolver, expected
):
    facts["events"] += [
        support_event("D1", "DISPUTE_OPENED", "S1", "2026-01-09T03:00:00Z"),
        support_event("D2", "DISPUTE_RESOLVED", resolver, "2026-01-09T11:00:00+07:00", "D1"),
    ]
    data = api[1](facts).json()["data"]
    assert data["decision"] == expected
    assert data["facts"]["openDispute"] is (resolver != "B1")


def test_referenced_events_are_lookup_only_and_cannot_complete_evidence(api, facts):
    evidence = facts["events"].pop()
    facts["referencedEvents"] = [evidence]
    data = api[1](facts).json()["data"]
    assert data["decision"] == "HOLD"
    assert data["facts"]["evidence"] == []
    assert data["facts"]["missing"] == ["DELIVERY"]


def test_verified_rule_hash_is_returned_and_file_store_is_replaceable_without_mutation(facts):
    store = FileRuleSetStore()
    scope = store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:DELIVERY")
    assert len(scope.sha256) == 64
    store.resolve(scope.id, scope.version, "R_GOODS_STD:DELIVERY", scope.sha256)
    scope.rules[0]["decision"] = "RELEASE"
    assert (
        store.resolve(scope.id, scope.version, "R_GOODS_STD:DELIVERY").rules[0]["decision"]
        == "HOLD"
    )
    assert canonical({"b": 1, "a": "Việt Nam"}) == b'{"a":"Vi\xe1\xbb\x87t Nam","b":1}'


def test_request_dto_matches_published_schema(facts):
    from app.domain.facts import EvaluationRequest

    spec = yaml.safe_load(Path("service/openapi.yaml").read_text())
    schema = {"$ref": "#/components/schemas/EvaluationRequest", "components": spec["components"]}
    Draft202012Validator(schema).validate(facts)
    assert EvaluationRequest.model_validate(facts).schema_name == "SCW_MILESTONE_FACTS_V1"


def test_published_hash_is_checked_without_any_default_version_alias(api, facts):
    store = FileRuleSetStore()
    scope = store.resolve("R_GOODS_STD", "1.0.0", "R_GOODS_STD:DELIVERY")
    facts["ruleSet"]["sha256"] = scope.sha256
    response = api[1](facts)
    assert response.status_code == 200
    assert response.json()["data"]["reproducibility"]["ruleSet"]["sha256"] == scope.sha256
    facts["ruleSet"].update(version="1")
    assert api[1](facts).json()["code"] == "RULE_SET_NOT_FOUND"


@pytest.mark.parametrize("dry_run", [True, False])
def test_unpublished_sets_are_not_silently_used(api, facts, tmp_path, dry_run):
    from app.routers.evaluations import rule_set_store

    document = json.loads(Path("app/domain/rule_sets/standard.json").read_text())
    document["ruleSets"][0]["status"] = "DRAFT"
    source = tmp_path / "handwritten-rules.json"
    source.write_text(json.dumps(document))
    api[0].app.dependency_overrides[rule_set_store] = lambda: FileRuleSetStore(source)
    facts["dryRun"] = dry_run
    response = api[1](facts)
    assert response.status_code == 422
    assert response.json()["code"] == "RULE_SET_UNPUBLISHED"


def test_a_rule_evaluation_error_is_a_hold_with_failed_trace_not_a_5xx(api, facts, tmp_path):
    from app.routers.evaluations import rule_set_store

    document = json.loads(Path("app/domain/rule_sets/standard.json").read_text())
    document["rules"][0]["condition_expression"] = "planned_payment_vnd_mn / 0 > 0"
    source = tmp_path / "handwritten-rules.json"
    source.write_text(json.dumps(document))
    api[0].app.dependency_overrides[rule_set_store] = lambda: FileRuleSetStore(source)
    response = api[1](facts)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["decision"] == "HOLD"
    assert data["selection"] == "RULE_ERROR_FALLBACK"
    assert any(row["outcome"] == "FAILED" for row in data["trace"]["rules"])


def test_permission_is_checked_before_loading_or_resolving_rules(api, facts):
    from app.routers.evaluations import rule_set_store

    def forbidden():
        raise AssertionError("Permission must be checked before rule-store access")

    api[0].app.dependency_overrides[rule_set_store] = forbidden
    assert api[1](facts, role="SUPPLIER").status_code == 403


def test_api_returns_rejection_and_missing_evidence_from_the_actual_engine(api, facts):
    facts["parties"].append(
        {
            "id": "A1",
            "type": "APPROVER",
            "parentId": "B1",
            "allowedEventTypes": ["REJECTION"],
            "approvalRole": "CONTRACT_OWNER",
            "canApprovePayment": True,
            "status": "ACTIVE",
        }
    )
    facts["events"].append(
        {
            "id": "R1",
            "contractId": "C1",
            "milestoneId": "M1",
            "type": "REJECTION",
            "status": "REJECTED",
            "actorPartyId": "A1",
            "occurredAt": "2026-01-09T12:00:00+07:00",
        }
    )
    rejected = api[1](facts).json()["data"]
    assert (rejected["decision"], rejected["reasonCode"], rejected["amounts"]["payableVnd"]) == (
        "REJECT",
        "REJECTION_PRESENT",
        "0",
    )
    facts["events"] = []
    missing = api[1](facts).json()["data"]
    assert (missing["decision"], missing["reasonCode"]) == ("HOLD", "MISSING_REQUIRED_EVENT")


def test_optional_empty_transport_fields_remain_compatible_with_the_published_schema(api, facts):
    facts["events"][0].update(documentId="", referenceEventId="")
    facts["parties"][0]["parentId"] = ""
    response = api[1](facts)
    assert response.status_code == 200
    assert response.json()["data"]["decision"] == "RELEASE"


def test_long_leading_zero_money_remains_a_valid_integer_without_parser_overflow(api, facts):
    facts["contract"]["valueVnd"] = "0" * 5000 + "500"
    facts["milestone"]["plannedVnd"] = "0" * 5000 + "500"
    response = api[1](facts)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["amounts"]["plannedVnd"] == data["amounts"]["payableVnd"] == "500"
    assert data["reproducibility"]["factsSha256"] == hashlib.sha256(canonical(facts)).hexdigest()


@pytest.mark.parametrize(
    "rule_set", ["R_GOODS_STD", "R_SERVICE_STD", "R_SOFTWARE_STD", "R_MAINTENANCE_STD"]
)
def test_custom_milestone_uses_eight_common_rules(api, facts, rule_set):
    facts["ruleSet"]["id"] = rule_set
    facts["milestone"]["type"] = "CUSTOM_HANDOVER"
    facts["milestone"]["ruleScope"] = f"{rule_set}:CUSTOM_HANDOVER"
    result = api[1](facts)
    assert result.status_code == 200, result.text
    data = result.json()["data"]
    assert data["decision"] == "RELEASE"
    assert len(data["trace"]["rules"]) == 8
    assert data["ruleId"].startswith(f"{rule_set}:CUSTOM_HANDOVER:")
    assert (
        data["reproducibility"]["ruleSet"]["sha256"]
        == FileRuleSetStore()
        .resolve(
            rule_set,
            "1.0.0",
            next(
                iter(
                    next(row for row in FileRuleSetStore().seed_rows() if row["id"] == rule_set)[
                        "scopes"
                    ]
                )
            ),
        )
        .sha256
    )


def test_existing_handwritten_result_and_both_hashes_are_unchanged(facts):
    from app.domain.evaluation import evaluate_bundle
    from app.domain.facts import EvaluationRequest

    data = evaluate_bundle(EvaluationRequest.model_validate(facts), FileRuleSetStore())
    assert data["decision"] == "RELEASE"
    assert data["amounts"]["payableVnd"] == "500"
    assert (
        data["reproducibility"]["factsSha256"]
        == "f3da4e0f88097d8dcb5e86b144ad4a2450b70c7334fe419ba5710f726ad1acea"
    )
    assert (
        data["reproducibility"]["decisionSha256"]
        == "c3057c0c654f4108a816fede430960a883c45ed7c90775b5833c90a1217579bd"
    )


@pytest.mark.parametrize("scope", ["R_GOODS_STD:OTHER", "R_GOODS_STD:DELIVERY"])
def test_unknown_type_cannot_reuse_another_scope(api, facts, scope):
    facts["milestone"].update(type="CUSTOM_HANDOVER", ruleScope=scope)
    assert api[1](facts).status_code == 422
