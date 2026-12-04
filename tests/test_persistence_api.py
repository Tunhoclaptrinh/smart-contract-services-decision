"""Persistence/read routes use real authentication and the event-envelope contract."""

import copy
import json
import time
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from test_evaluations import api as api
from test_evaluations import facts as facts
from test_evaluations import response_schema as response_schema
from test_storage import postgres_repository as postgres_repository
from test_template import keys as keys
from test_template import token

from app.domain.persistence import decision_digest
from app.domain.runtime import runtime_for
from app.main import create_app


@pytest.fixture()
def event_schema():
    return Draft202012Validator(
        json.loads(Path("tests/schemas/event-envelope.v1.json").read_text()),
        format_checker=FormatChecker(),
    )


def headers(keys, organization="B010", role="CONTRACT_OWNER"):
    return {"authorization": f"Bearer {token(keys, org=organization, role=role)}"}


@pytest.fixture(scope="module")
def evaluation_reader_schemas():
    spec = yaml.safe_load(Path("service/openapi.yaml").read_text())
    routes = {
        "/evaluations/{evaluationId}": "evaluation",
        "/evaluations/{evaluationId}/trace": "trace",
    }
    validators = {}
    for path, name in routes.items():
        operation = spec["paths"][path]["get"]
        response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        validators[name] = Draft202012Validator(
            {
                "$ref": "#/components/schemas/Envelope",
                "allOf": [response_schema],
                "components": spec["components"],
            },
            format_checker=FormatChecker(),
        )
        assert operation["x-permission"] == "engine:read"
        assert {"400", "401", "403", "404", "503"} <= set(operation["responses"])
        example = operation["responses"]["200"]["content"]["application/json"]["example"]
        validators[name].validate(example)
    return validators


def test_post_openapi_example_keeps_only_current_amount_and_trace_fields():
    spec = yaml.safe_load(Path("service/openapi.yaml").read_text())
    example = spec["paths"]["/evaluations"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["examples"]["penaltyMS0020"]["value"]["data"]
    assert set(example["amounts"]) == {"plannedVnd", "payableVnd", "penaltyVnd"}
    assert "rawPenaltyVnd" not in example["amounts"]
    assert "engineAmounts" not in example["trace"]
    assert example["trace"]["penalty"]["exact"] == "8100000/1"
    evaluation_example = spec["paths"]["/evaluations/{evaluationId}"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["example"]["data"]
    trace_example = spec["paths"]["/evaluations/{evaluationId}/trace"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["example"]["data"]
    assert evaluation_example["reproducibility"]["decisionSha256"] == decision_digest(
        evaluation_example
    )
    assert trace_example == {
        **evaluation_example["trace"],
        "evaluationId": evaluation_example["evaluationId"],
    }


def test_saved_result_and_trace_are_readable_and_replays_return_the_exact_original(
    api, facts, keys, event_schema
):
    client, post = api
    first = post(facts).json()["data"]
    second = post(facts).json()["data"]
    assert first == second
    uuid.UUID(first["evaluationId"])
    assert first["reproducibility"]["decisionSha256"] == decision_digest(first)
    assert client.get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"] == first
    assert (
        client.get("/api/v1/decisions/M1/trace", headers=headers(keys)).json()["data"]
        == first["trace"]
    )
    repository = runtime_for(client.app).repository
    outbox = repository.pending()
    assert len(outbox) == 1
    event = outbox[0].event
    event_schema.validate(event)
    assert event["source"] == "decision" and event["version"] == 1
    assert event["subject"] == {"resource": "evaluations", "id": first["evaluationId"]}
    assert event["actor"] == {"id": "u1", "role": "CONTRACT_OWNER", "organizationId": "B010"}
    assert event["requestId"] == "eval-request"
    assert event["data"] == {
        "milestoneId": "M1",
        "evaluationId": first["evaluationId"],
        "decision": "RELEASE",
        "payableVnd": "500",
        "penaltyVnd": "0",
        "ruleSetVersion": "1.0.0",
        "factsSha256": first["reproducibility"]["factsSha256"],
        "decisionSha256": first["reproducibility"]["decisionSha256"],
        "recipientIds": [],
    }
    assert event["data"]["factsSha256"] == first["reproducibility"]["factsSha256"]
    assert event["data"]["decisionSha256"] == first["reproducibility"]["decisionSha256"]


def test_event_schema_accepts_legacy_v1_and_rejects_invalid_hashes(api, facts, event_schema):
    api[1](facts)
    event = copy.deepcopy(runtime_for(api[0].app).repository.pending()[0].event)
    event["data"].pop("factsSha256")
    event["data"].pop("decisionSha256")
    event_schema.validate(event)

    for field in ("factsSha256", "decisionSha256"):
        malformed = copy.deepcopy(event)
        malformed["data"][field] = "invalid-hash"
        with pytest.raises(ValidationError):
            event_schema.validate(malformed)


def test_dry_run_does_not_create_a_decision_trace_or_outbox(api, facts, keys):
    facts["dryRun"] = True
    data = api[1](facts).json()["data"]
    assert data["persisted"] is False and "evaluationId" not in data
    repository = runtime_for(api[0].app).repository
    assert repository.latest("M1", "B010") is None
    assert repository.latest_trace("M1", "B010") is None
    assert repository.pending() == []
    response = api[0].get("/api/v1/decisions/M1", headers=headers(keys))
    assert response.status_code == 404 and response.json()["code"] == "DECISION_NOT_FOUND"


@pytest.mark.parametrize("path", ["/api/v1/decisions/M1", "/api/v1/decisions/M1/trace"])
def test_organization_and_read_permissions_are_enforced_for_both_routes(api, facts, keys, path):
    api[1](facts)
    assert api[0].get(path).status_code == 401
    assert api[0].get(path, headers=headers(keys, role="SUPPLIER")).status_code == 403
    response = api[0].get(path, headers=headers(keys, organization="another-org"))
    assert response.status_code == 404 and response.json()["code"] == "DECISION_NOT_FOUND"
    assert api[0].get(path, headers=headers(keys, role="ADMIN_AUDITOR")).status_code == 200
    assert (
        api[0]
        .get(path, headers=headers(keys, organization="another-org", role="ADMIN_AUDITOR"))
        .status_code
        == 404
    )


def test_cross_organization_duplicate_does_not_leak_or_create_a_second_event(api, facts, keys):
    first = api[1](facts).json()["data"]
    response = api[0].post("/api/v1/evaluations", json=facts, headers=headers(keys, "another-org"))
    assert response.status_code == 404 and response.json()["code"] == "DECISION_NOT_FOUND"
    assert len(runtime_for(api[0].app).repository.pending()) == 1
    assert api[0].get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"] == first


def test_latest_route_updates_only_for_new_facts(api, facts, keys):
    first = api[1](facts).json()["data"]
    next_facts = copy.deepcopy(facts)
    next_facts["contract"]["autoReleaseAllowed"] = True
    second = api[1](next_facts).json()["data"]
    assert second["evaluationId"] != first["evaluationId"]
    latest = api[0].get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"]
    assert latest == second
    assert api[1](facts).json()["data"] == first
    assert api[0].get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"] == second


def test_evaluation_and_trace_routes_pin_each_result_by_id(
    api, facts, keys, evaluation_reader_schemas
):
    client, post = api
    first = post(facts).json()["data"]
    time.sleep(0.01)
    next_facts = copy.deepcopy(facts)
    next_facts["contract"]["autoReleaseAllowed"] = True
    second = post(next_facts).json()["data"]
    assert first["evaluationId"] != second["evaluationId"]
    assert first["reproducibility"]["factsSha256"] != second["reproducibility"]["factsSha256"]

    latest = client.get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"]
    assert latest == second
    first_response = client.get(
        f"/api/v1/evaluations/{first['evaluationId']}", headers=headers(keys)
    )
    assert first_response.status_code == 200
    evaluation_reader_schemas["evaluation"].validate(first_response.json())
    assert first_response.json()["data"] == first
    second_response = client.get(
        f"/api/v1/evaluations/{second['evaluationId']}", headers=headers(keys)
    )
    assert second_response.status_code == 200
    evaluation_reader_schemas["evaluation"].validate(second_response.json())
    assert second_response.json()["data"] == second

    first_trace_response = client.get(
        f"/api/v1/evaluations/{first['evaluationId']}/trace", headers=headers(keys)
    )
    second_trace_response = client.get(
        f"/api/v1/evaluations/{second['evaluationId']}/trace", headers=headers(keys)
    )
    assert first_trace_response.status_code == second_trace_response.status_code == 200
    evaluation_reader_schemas["trace"].validate(first_trace_response.json())
    evaluation_reader_schemas["trace"].validate(second_trace_response.json())
    first_trace = first_trace_response.json()["data"]
    second_trace = second_trace_response.json()["data"]
    assert first_trace == {**first["trace"], "evaluationId": first["evaluationId"]}
    assert second_trace == {**second["trace"], "evaluationId": second["evaluationId"]}

    assert post(facts).json()["data"] == first
    assert client.get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"] == second
    assert len(runtime_for(client.app).repository.pending()) == 2


@pytest.mark.parametrize(
    "path_template",
    ["/api/v1/evaluations/{evaluation_id}", "/api/v1/evaluations/{evaluation_id}/trace"],
)
def test_evaluation_id_routes_enforce_read_permission_and_organization_scope(
    api, facts, keys, path_template
):
    client, post = api
    evaluation_id = post(facts).json()["data"]["evaluationId"]
    path = path_template.format(evaluation_id=evaluation_id)

    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers(keys, role="SUPPLIER")).status_code == 403
    assert client.get(path, headers=headers(keys, organization="")).status_code == 403
    response = client.get(path, headers=headers(keys, organization="another-org"))
    assert response.status_code == 404
    assert response.json()["code"] == "DECISION_NOT_FOUND"
    admin_response = client.get(
        path,
        headers=headers(keys, organization="another-org", role="ADMIN_AUDITOR"),
    )
    assert admin_response.status_code == 404
    assert admin_response.json()["code"] == "DECISION_NOT_FOUND"


@pytest.mark.parametrize(
    "suffix",
    ["", "/trace"],
)
def test_evaluation_id_routes_return_404_for_unknown_ids(api, keys, suffix):
    response = api[0].get(f"/api/v1/evaluations/{uuid.uuid4()}{suffix}", headers=headers(keys))
    assert response.status_code == 404
    assert response.json()["code"] == "DECISION_NOT_FOUND"


def test_missing_organization_cannot_persist_but_dry_run_remains_available(api, facts, keys):
    authorization = headers(keys, organization="")
    assert api[0].post("/api/v1/evaluations", json=facts, headers=authorization).status_code == 403
    facts["dryRun"] = True
    assert api[0].post("/api/v1/evaluations", json=facts, headers=authorization).status_code == 200


def test_real_postgres_startup_persistence_dry_run_replay_and_reads(
    postgres_repository,
    keys,
    facts,
    monkeypatch,
    event_schema,
):
    monkeypatch.setenv("DATABASE_URL", postgres_repository.database_url)
    monkeypatch.setenv("PG_SCHEMA", postgres_repository.schema)
    with TestClient(create_app()) as client:
        first = client.post("/api/v1/evaluations", json=facts, headers=headers(keys))
        assert first.status_code == 200, first.text
        data = first.json()["data"]
        assert data["persisted"] is True
        assert (
            client.post("/api/v1/evaluations", json=facts, headers=headers(keys)).json()["data"]
            == data
        )
        facts["dryRun"] = True
        dry = client.post("/api/v1/evaluations", json=facts, headers=headers(keys)).json()["data"]
        assert dry["persisted"] is False and "evaluationId" not in dry
        assert client.get("/api/v1/decisions/M1", headers=headers(keys)).json()["data"] == data
        assert (
            client.get("/api/v1/decisions/M1/trace", headers=headers(keys)).json()["data"]
            == data["trace"]
        )
        assert (
            client.get(f"/api/v1/evaluations/{data['evaluationId']}", headers=headers(keys)).json()[
                "data"
            ]
            == data
        )
        pinned_trace = client.get(
            f"/api/v1/evaluations/{data['evaluationId']}/trace", headers=headers(keys)
        ).json()["data"]
        assert pinned_trace == {**data["trace"], "evaluationId": data["evaluationId"]}
        assert (
            client.get(
                "/api/v1/decisions/M1", headers=headers(keys, organization="another-org")
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/evaluations/{data['evaluationId']}",
                headers=headers(keys, organization="another-org"),
            ).status_code
            == 404
        )
        pending = postgres_repository.pending()
        assert len(pending) == 1
        event_schema.validate(pending[0].event)
        event = pending[0].event
        assert event["data"]["factsSha256"] == data["reproducibility"]["factsSha256"]
        assert event["data"]["decisionSha256"] == data["reproducibility"]["decisionSha256"]
        with postgres_repository._connect() as connection:
            row = connection.execute(
                postgres_repository._query(
                    'SELECT "factsJson","actor","plannedVnd","confidence" FROM {schema}.evaluations'
                )
            ).fetchone()
            assert row["factsJson"] == {
                key: value for key, value in facts.items() if key != "dryRun"
            }
            assert row["actor"]["organizationId"] == "B010"
            assert row["plannedVnd"] == "500"


def test_storage_failure_is_503_but_a_dry_run_still_needs_no_database(
    postgres_repository,
    keys,
    facts,
    monkeypatch,
):
    import psycopg

    monkeypatch.setenv("DATABASE_URL", postgres_repository.database_url)
    monkeypatch.setenv("PG_SCHEMA", postgres_repository.schema)
    with TestClient(create_app()) as client:
        repository = runtime_for(client.app).repository

        def offline():
            raise psycopg.OperationalError("Injected unavailable storage")

        with monkeypatch.context() as patch:
            patch.setattr(repository, "_connect", offline)
            response = client.post("/api/v1/evaluations", json=facts, headers=headers(keys))
            assert response.status_code == 503
            assert response.json()["code"] == "STORAGE_UNAVAILABLE"
            evaluation_id = "41173012-b6dc-486d-b35b-bce069d440d7"
            for suffix in ["", "/trace"]:
                response = client.get(
                    f"/api/v1/evaluations/{evaluation_id}{suffix}", headers=headers(keys)
                )
                assert response.status_code == 503
                assert response.json()["code"] == "STORAGE_UNAVAILABLE"
            facts["dryRun"] = True
            response = client.post("/api/v1/evaluations", json=facts, headers=headers(keys))
            assert response.status_code == 200
            assert response.json()["data"]["persisted"] is False
        assert postgres_repository.pending() == []
