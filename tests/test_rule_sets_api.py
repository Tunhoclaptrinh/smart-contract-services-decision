"""Rule catalog contracts run against memory and disposable PostgreSQL schemas."""

import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from psycopg.types.json import Jsonb
from test_evaluations import facts as facts
from test_persistence_api import event_schema as event_schema
from test_persistence_api import headers
from test_storage import postgres_repository as postgres_repository
from test_template import keys as keys

from app.domain.rule_management import RuleSetInput, validate_scopes
from app.domain.rule_sets import FileRuleSetStore, canonical
from app.domain.runtime import runtime_for
from app.domain.storage import MemoryEvaluationRepository, RuleVersionConflict
from app.main import create_app


@pytest.fixture(params=["memory", "postgres"])
def catalog_api(request, monkeypatch, keys):
    if request.param == "postgres":
        repository = request.getfixturevalue("postgres_repository")
        monkeypatch.setenv("DATABASE_URL", repository.database_url)
        monkeypatch.setenv("PG_SCHEMA", repository.schema)
    with TestClient(create_app()) as client:
        yield client, runtime_for(client.app).repository, headers(keys)


@pytest.fixture()
def draft():
    # A small handwritten, fail-closed rule set; it always holds a delivery milestone.
    return {
        "id": "HANDWRITTEN_HOLD",
        "version": "2.0.0",
        "scopes": {
            "HOLD_DELIVERY": {
                "milestoneType": "DELIVERY",
                "rules": [
                    {
                        "ruleId": "HOLD_FALLBACK",
                        "priority": 80,
                        "conditionExpression": "ELSE",
                        "decision": "HOLD",
                        "reasonCode": "UNRESOLVED_CONDITION",
                        "penaltyAmountFormula": "0",
                        "payableAmountFormula": "0",
                    }
                ],
            }
        },
    }


def create(catalog_api, draft):
    client, _, authorization = catalog_api
    return client.post("/api/v1/rule-sets", json=draft, headers=authorization)


def publish(catalog_api, draft):
    client, _, authorization = catalog_api
    return client.post(
        f"/api/v1/rule-sets/{draft['id']}/publish",
        json={"version": draft["version"]},
        headers=authorization,
    )


def stored_scopes(repository, identifier, version, change):
    row = repository.get_rule(identifier, version)
    change(row["scopes"])
    if isinstance(repository, MemoryEvaluationRepository):
        repository._rule_sets[(identifier, version)] = row
    else:
        with repository._connect() as connection:
            connection.execute(
                repository._query(
                    "UPDATE {schema}.rule_sets SET scopes=%s WHERE id=%s AND version=%s"
                ),
                (Jsonb(row["scopes"]), identifier, version),
            )


def test_seed_is_idempotent_and_preserves_original_rule_hashes_and_scopes(catalog_api):
    client, repository, authorization = catalog_api
    first = client.get("/api/v1/rule-sets", headers=authorization).json()["data"]
    assert len(first) == 4
    repository.initialize()
    repository.seed_rules(FileRuleSetStore().seed_rows())
    assert client.get("/api/v1/rule-sets", headers=authorization).json()["data"] == first
    for row in first:
        assert row["status"] == "PUBLISHED" and row["publishedAt"]
        for scope, value in row["scopes"].items():
            original = FileRuleSetStore().resolve(row["id"], row["version"], scope)
            resolved = runtime_for(client.app).rule_sets.resolve(row["id"], row["version"], scope)
            assert original == resolved
            assert value["rules"] == list(original.rules)


def test_create_publish_and_evaluate_use_the_persisted_rule_version(
    catalog_api, draft, facts, event_schema
):
    client, repository, authorization = catalog_api
    created = create(catalog_api, draft)
    assert created.status_code == 200, created.text
    row = created.json()["data"]
    assert row["status"] == "DRAFT" and row["publishedAt"] is None
    assert (
        row["sha256"]
        == hashlib.sha256(
            canonical({name: row[name] for name in ["id", "version", "scopes"]})
        ).hexdigest()
    )
    assert repository.pending() == []
    facts["ruleSet"] = {"id": draft["id"], "version": draft["version"]}
    facts["milestone"]["ruleScope"] = "HOLD_DELIVERY"
    unavailable = client.post("/api/v1/evaluations", json=facts, headers=authorization)
    assert unavailable.status_code == 422 and unavailable.json()["code"] == "RULE_SET_UNPUBLISHED"
    result = publish(catalog_api, draft)
    assert result.status_code == 200, result.text
    published = result.json()["data"]
    assert published["status"] == "PUBLISHED" and published["publishedAt"]
    assert published["sha256"] == row["sha256"]
    pending = repository.pending()
    assert len(pending) == 1
    event = pending[0].event
    event_schema.validate(event)
    assert event["type"] == "rule_set.published" and event["source"] == "decision"
    assert event["subject"] == {"resource": "rule-sets", "id": draft["id"]}
    assert event["organizationId"] == "B010"
    assert event["data"] == {"ruleSetId": draft["id"], "version": draft["version"]}
    evaluated = client.post("/api/v1/evaluations", json=facts, headers=authorization)
    assert evaluated.status_code == 200, evaluated.text
    data = evaluated.json()["data"]
    assert data["persisted"] is True and data["decision"] == "HOLD"
    assert data["reproducibility"]["ruleSet"] == {
        "id": draft["id"],
        "version": draft["version"],
        "sha256": row["sha256"],
    }
    events = repository.pending()
    assert len(events) == 2
    decision_event = next(item.event for item in events if item.event["type"] == "decision.made")
    assert decision_event["data"]["ruleSetVersion"] == draft["version"]
    event_schema.validate(decision_event)


def test_catalog_responses_match_the_openapi_contract(catalog_api, draft):
    client, _, authorization = catalog_api
    spec = yaml.safe_load(Path("service/openapi.yaml").read_text())
    responses = [
        ("/rule-sets", "get", client.get("/api/v1/rule-sets", headers=authorization)),
        ("/rule-sets", "post", create(catalog_api, draft)),
        ("/rule-sets/{id}/publish", "post", publish(catalog_api, draft)),
    ]
    for path, method, response in responses:
        assert response.status_code == 200, response.text
        schema = spec["paths"][path][method]["responses"]["200"]["content"]["application/json"][
            "schema"
        ]
        Draft202012Validator(
            {**schema, "components": spec["components"]}, format_checker=FormatChecker()
        ).validate(response.json())


def test_version_cannot_be_overwritten_or_republished(catalog_api, draft):
    assert create(catalog_api, draft).status_code == 200
    duplicate = create(catalog_api, draft)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "RULE_SET_VERSION_EXISTS"
    assert publish(catalog_api, draft).status_code == 200
    for response in [create(catalog_api, draft), publish(catalog_api, draft)]:
        assert response.status_code == 409 and response.json()["code"] == "RULE_VERSION_IMMUTABLE"
    assert len(catalog_api[1].pending()) == 1


@pytest.mark.parametrize(
    "case",
    [
        "expression",
        "penalty_expression",
        "payable_expression",
        "unsafe",
        "no_fallback",
        "duplicate_priority",
        "duplicate_id",
    ],
)
def test_invalid_draft_is_rejected_by_field_without_any_write(catalog_api, draft, case):
    rules = draft["scopes"]["HOLD_DELIVERY"]["rules"]
    if case.endswith("expression"):
        name = {
            "expression": "conditionExpression",
            "penalty_expression": "penaltyAmountFormula",
            "payable_expression": "payableAmountFormula",
        }[case]
        rules[0][name] = "__import__('os')"
    elif case == "unsafe":
        rules[0].update(decision="RELEASE", payableAmountFormula="planned_payment_vnd_mn")
    elif case == "no_fallback":
        rules[0]["conditionExpression"] = "open_dispute == TRUE"
    else:
        rules.append({**rules[0], "ruleId": "OTHER", "priority": 70})
        rules[-1]["priority" if case == "duplicate_priority" else "ruleId"] = rules[0][
            "priority" if case == "duplicate_priority" else "ruleId"
        ]
    response = create(catalog_api, draft)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "RULE_SET_INVALID"
    assert response.json()["errors"][0]["field"].startswith("scopes.HOLD_DELIVERY.rules")
    assert catalog_api[1].get_rule(draft["id"], draft["version"]) is None
    assert catalog_api[1].pending() == []


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body.update(extra="forbidden"),
        lambda body: body.update(status="PUBLISHED"),
        lambda body: body["scopes"]["HOLD_DELIVERY"]["rules"][0].update(priority="80"),
    ],
)
def test_new_dtos_forbid_extra_fields_and_coercion(catalog_api, draft, change):
    change(draft)
    response = create(catalog_api, draft)
    assert response.status_code == 400
    issue = response.json()["errors"][0]
    assert issue["code"] in {"UNKNOWN_FIELD", "INVALID_NUMBER"}
    assert response.json()["code"] == f"{issue['code']}:{issue['field']}"


def test_publish_rechecks_safety_and_rolls_back_unsafe_versions(catalog_api, draft):
    create(catalog_api, draft)
    repository = catalog_api[1]
    stored_scopes(
        repository,
        draft["id"],
        draft["version"],
        lambda scopes: scopes["HOLD_DELIVERY"]["rules"][0].update(
            decision="RELEASE", payable_amount_formula="planned_payment_vnd_mn"
        ),
    )
    response = publish(catalog_api, draft)
    assert response.status_code == 409 and response.json()["code"] == "RULE_VERSION_UNSAFE"
    assert repository.get_rule(draft["id"], draft["version"])["status"] == "DRAFT"
    assert repository.pending() == []


def test_all_catalog_operations_require_the_declared_permissions(catalog_api, draft, keys):
    client, _, _ = catalog_api
    for method, path, body in [
        ("GET", "/api/v1/rule-sets", None),
        ("POST", "/api/v1/rule-sets", draft),
        ("POST", "/api/v1/rule-sets/UNKNOWN/publish", {"version": "1"}),
    ]:
        assert client.request(method, path, json=body).status_code == 401
        assert (
            client.request(
                method, path, json=body, headers=headers(keys, role="SUPPLIER")
            ).status_code
            == 403
        )
        if method == "POST":
            assert (
                client.request(
                    method, path, json=body, headers=headers(keys, role="LEGAL_REVIEWER")
                ).status_code
                == 403
            )
    assert (
        client.get("/api/v1/rule-sets", headers=headers(keys, role="LEGAL_REVIEWER")).status_code
        == 200
    )


@pytest.mark.parametrize(
    "case,code",
    [
        ("missing", "RULE_SET_NOT_FOUND"),
        ("hash", "RULE_SET_HASH_MISMATCH"),
        ("scope", "RULE_SCOPE_NOT_FOUND"),
    ],
)
def test_database_lookup_retains_existing_errors(catalog_api, facts, case, code):
    if case == "missing":
        facts["ruleSet"]["version"] = "missing"
    elif case == "hash":
        facts["ruleSet"]["sha256"] = "0" * 64
    else:
        facts["milestone"]["ruleScope"] = "MISSING_SCOPE"
    response = catalog_api[0].post("/api/v1/evaluations", json=facts, headers=catalog_api[2])
    assert response.status_code == 422 and response.json()["code"] == code


def test_unknown_publish_and_invalid_publish_body(catalog_api):
    client, _, authorization = catalog_api
    response = client.post(
        "/api/v1/rule-sets/UNKNOWN/publish", json={"version": "1"}, headers=authorization
    )
    assert response.status_code == 422 and response.json()["code"] == "RULE_SET_NOT_FOUND"
    for body in [{}, {"version": "1", "status": "PUBLISHED"}]:
        assert (
            client.post(
                "/api/v1/rule-sets/UNKNOWN/publish", json=body, headers=authorization
            ).status_code
            == 400
        )
    response = client.post(
        "/api/v1/rule-sets/invalid%20identifier/publish",
        json={"version": "1"},
        headers=authorization,
    )
    assert response.status_code == 400


def test_concurrent_publications_create_only_one_event(catalog_api, draft, event_schema):
    create(catalog_api, draft)
    repository = catalog_api[1]

    def attempt(_):
        event = {
            "id": str(uuid.uuid4()),
            "type": "rule_set.published",
            "version": 1,
            "occurredAt": datetime.now(UTC).isoformat(),
            "source": "decision",
            "organizationId": "B010",
            "subject": {"resource": "rule-sets", "id": draft["id"]},
            "data": {"ruleSetId": draft["id"], "version": draft["version"]},
        }
        try:
            repository.publish_rule(
                draft["id"],
                draft["version"],
                lambda scopes: validate_scopes(scopes, publishing=True),
                event,
            )
            return True
        except RuleVersionConflict:
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(8)))
    assert results.count(True) == 1
    assert len(repository.pending()) == 1
    event_schema.validate(repository.pending()[0].event)


def test_postgres_publication_and_outbox_are_one_transaction(postgres_repository, draft):
    repository = postgres_repository
    repository.create_rule(RuleSetInput.model_validate(draft).draft())
    with repository._connect() as connection:
        connection.execute(
            repository._query(
                "ALTER TABLE {schema}.outbox ADD CONSTRAINT injected_failure CHECK (false)"
            )
        )
    from app.domain.storage import StorageUnavailable

    with pytest.raises(StorageUnavailable):
        repository.publish_rule(
            draft["id"],
            draft["version"],
            lambda scopes: validate_scopes(scopes, publishing=True),
            {"id": str(uuid.uuid4()), "occurredAt": datetime.now(UTC).isoformat()},
        )
    row = repository.get_rule(draft["id"], draft["version"])
    assert row["status"] == "DRAFT" and row["publishedAt"] is None
    assert repository.pending() == []


def test_restart_preserves_published_versions_and_their_hashes(
    postgres_repository, monkeypatch, keys, draft
):
    monkeypatch.setenv("DATABASE_URL", postgres_repository.database_url)
    monkeypatch.setenv("PG_SCHEMA", postgres_repository.schema)
    with TestClient(create_app()) as client:
        catalog = client, runtime_for(client.app).repository, headers(keys)
        create(catalog, draft)
        published = publish(catalog, draft).json()["data"]
        original = client.get("/api/v1/rule-sets", headers=headers(keys)).json()["data"]
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/rule-sets", headers=headers(keys)).json()["data"] == original
        resolved = runtime_for(client.app).rule_sets.resolve(
            draft["id"], draft["version"], "HOLD_DELIVERY"
        )
        assert resolved.sha256 == published["sha256"]
        assert len(postgres_repository.pending()) == 1
