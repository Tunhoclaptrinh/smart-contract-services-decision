"""The Execution service key only authorizes the narrow internal evaluation route."""

from test_evaluations import api as api
from test_evaluations import facts as facts
from test_evaluations import response_schema as response_schema
from test_template import keys as keys

from app.domain.runtime import runtime_for


def body(facts, members):
    return {"facts": facts, "notification": {"members": members}}


def test_internal_evaluation_keeps_first_recipients_on_replay(api, facts, monkeypatch):
    monkeypatch.setenv("EXECUTION_DECISION_KEY", "decision-internal-secret-key-32-characters")
    client, _ = api
    headers = {
        "x-execution-key": "decision-internal-secret-key-32-characters",
        "x-request-id": "internal-evaluation-test",
    }
    members = [
        {"userId": "buyer-one", "side": "BUYER", "milestones": [1]},
        {"userId": "buyer-one", "side": "BUYER", "milestones": [1]},
        {"userId": "buyer-unknown", "side": "BUYER", "milestones": None},
        {"userId": "supplier-one", "side": "SUPPLIER", "milestones": [1]},
    ]
    first = client.post(
        "/api/v1/internal/execution/evaluations", json=body(facts, members), headers=headers
    )
    assert first.status_code == 200, first.text
    saved = first.json()["data"]
    assert saved["persisted"] is True
    assert first.json()["requestId"] == "internal-evaluation-test"

    changed = [{"userId": "buyer-two", "side": "BUYER", "milestones": [1]}]
    replay = client.post(
        "/api/v1/internal/execution/evaluations", json=body(facts, changed), headers=headers
    )
    assert replay.status_code == 200
    assert replay.json()["data"] == saved
    pending = runtime_for(client.app).repository.pending()
    assert len(pending) == 1
    event = pending[0].event
    assert event["actor"]["id"] == "service:execution"
    assert event["organizationId"] == facts["contract"]["buyerId"]
    assert event["data"]["recipientIds"] == ["buyer-one"]
    assert event["data"]["factsSha256"] == saved["reproducibility"]["factsSha256"]
    assert event["data"]["decisionSha256"] == saved["reproducibility"]["decisionSha256"]


def test_internal_evaluation_requires_configured_matching_key(api, facts, monkeypatch):
    client, _ = api
    request_body = body(facts, [])
    url = "/api/v1/internal/execution/evaluations"
    monkeypatch.delenv("EXECUTION_DECISION_KEY", raising=False)
    assert client.post(url, json=request_body).status_code == 503

    monkeypatch.setenv("EXECUTION_DECISION_KEY", "decision-internal-secret-key-32-characters")
    assert client.post(url, json=request_body).status_code == 403
    short = client.post(url, json=request_body, headers={"x-execution-key": "short"})
    assert short.status_code == 403
    wrong = client.post(url, json=request_body, headers={"x-execution-key": "x" * 40})
    assert wrong.status_code == 403
    assert runtime_for(client.app).repository.pending() == []


def test_internal_dry_run_does_not_persist(api, facts, monkeypatch):
    monkeypatch.setenv("EXECUTION_DECISION_KEY", "decision-internal-secret-key-32-characters")
    client, _ = api
    facts["dryRun"] = True
    response = client.post(
        "/api/v1/internal/execution/evaluations",
        json=body(facts, []),
        headers={"x-execution-key": "decision-internal-secret-key-32-characters"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["persisted"] is False
    assert "evaluationId" not in response.json()["data"]
    assert runtime_for(client.app).repository.pending() == []
