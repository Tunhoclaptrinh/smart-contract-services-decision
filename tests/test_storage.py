"""One storage contract for memory and a disposable real PostgreSQL instance."""

import copy
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from test_evaluations import facts as facts

from app.auth import Actor
from app.domain.evaluation import evaluate_bundle
from app.domain.facts import EvaluationRequest
from app.domain.persistence import decision_digest, persist_evaluation
from app.domain.rule_sets import FileRuleSetStore
from app.domain.storage import (
    DecisionNotFound,
    MemoryEvaluationRepository,
    PostgresEvaluationRepository,
)


@pytest.fixture()
def postgres_repository():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; real PostgreSQL integration tests are optional")
    repository = PostgresEvaluationRepository(url, "decision_test_" + uuid.uuid4().hex)
    try:
        repository.initialize()
        repository.initialize()
        with repository._connect() as connection:
            version = connection.execute("SHOW server_version").fetchone()["server_version"]
            assert version.startswith("17."), "Integration tests require real PostgreSQL 17"
        yield repository
    finally:
        with repository._connect() as connection:
            connection.execute(repository._query("DROP SCHEMA IF EXISTS {schema} CASCADE"))


@pytest.fixture(params=["memory", "postgres"])
def repository(request):
    if request.param == "postgres":
        return request.getfixturevalue("postgres_repository")
    return MemoryEvaluationRepository()


@pytest.fixture()
def transaction_input(facts):
    def build(changes=None, recipient_ids=None):
        data = copy.deepcopy(facts)
        if changes:
            changes(data)
        body = EvaluationRequest.model_validate(data)
        draft = evaluate_bundle(body, FileRuleSetStore())
        captured = []

        class Capture:
            def persist(self, write, event):
                captured.append((write, event))
                return write.result

        actor = Actor("u1", "", "", "CONTRACT_OWNER", "ORG_A", None, ("engine:evaluate",))
        persist_evaluation(
            draft,
            body,
            actor,
            "transaction-test",
            Capture(),
            recipient_ids=recipient_ids,
        )
        return captured[0]

    return build


def table_counts(repository):
    if isinstance(repository, MemoryEvaluationRepository):
        return (len(repository._evaluations), len(repository._traces), len(repository._outbox))
    with repository._connect() as connection:
        return tuple(
            connection.execute(
                repository._query("SELECT count(*) AS count FROM {schema}." + table)
            ).fetchone()["count"]
            for table in ["evaluations", "traces", "outbox"]
        )


def test_atomic_save_reuses_the_exact_original_record(repository, transaction_input):
    first, first_event = transaction_input()
    retry, retry_event = transaction_input()
    saved = repository.persist(first, first_event)
    assert saved == repository.persist(retry, retry_event)
    assert saved["evaluationId"] == first.result["evaluationId"]
    assert saved["persisted"] is True
    assert table_counts(repository) == (1, 1, 1)
    assert repository.pending()[0].event == first_event
    assert repository.latest("M1", "ORG_A") == saved
    assert repository.latest_trace("M1", "ORG_A") == saved["trace"]


def test_notification_is_separate_and_first_recipient_list_survives_replay(
    repository, transaction_input
):
    first_write, first_event = transaction_input(recipient_ids=["buyer-user-001"])
    retry_write, retry_event = transaction_input(recipient_ids=["buyer-user-002"])

    assert "notification" not in first_write.facts
    assert "recipientIds" not in first_write.facts
    assert first_write.facts == retry_write.facts
    assert first_write.key == retry_write.key
    assert (
        first_write.result["reproducibility"]["factsSha256"]
        == retry_write.result["reproducibility"]["factsSha256"]
    )
    expected_digest = first_write.result["reproducibility"]["decisionSha256"]

    for recipients in (
        [],
        ["buyer-user-001"],
        ["buyer-user-002", "buyer-user-003"],
    ):
        with_notification_metadata = copy.deepcopy(first_write.result)
        with_notification_metadata["recipientIds"] = recipients

        assert decision_digest(with_notification_metadata) == expected_digest
    assert first_event["data"]["recipientIds"] == ["buyer-user-001"]
    assert retry_event["data"]["recipientIds"] == ["buyer-user-002"]

    saved = repository.persist(first_write, first_event)
    replayed = repository.persist(retry_write, retry_event)

    assert replayed == saved
    assert table_counts(repository) == (1, 1, 1)
    assert repository.pending()[0].event == first_event
    assert repository.pending()[0].event["data"]["recipientIds"] == ["buyer-user-001"]


def test_recipient_ids_default_empty_and_dedupe_preserves_order(transaction_input):
    _, empty_event = transaction_input()
    _, duplicate_event = transaction_input(
        recipient_ids=["buyer-user-001", "buyer-user-002", "buyer-user-001"]
    )

    assert empty_event["data"]["recipientIds"] == []
    assert duplicate_event["data"]["recipientIds"] == [
        "buyer-user-001",
        "buyer-user-002",
    ]


def test_invalid_recipient_ids_are_rejected_before_persistence(transaction_input):
    for recipient_ids in ([""], ["   "], [123], [None], "buyer-user-001"):
        with pytest.raises(ValueError):
            transaction_input(recipient_ids=recipient_ids)


def test_concurrent_replays_only_create_one_evaluation_trace_and_event(
    repository, transaction_input
):
    inputs = [transaction_input() for _ in range(8)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        saved = list(pool.map(lambda item: repository.persist(*item), inputs))
    assert len({item["evaluationId"] for item in saved}) == 1
    assert table_counts(repository) == (1, 1, 1)


def test_failure_after_staging_evaluation_and_trace_rolls_back_everything(
    repository, transaction_input
):
    write, event = transaction_input()
    event["data"]["injectedFailure"] = object()
    with pytest.raises(TypeError):
        repository.persist(write, event)
    assert table_counts(repository) == (0, 0, 0)
    assert repository.latest("M1", "ORG_A") is None


def test_organization_filter_applies_to_reads_traces_and_duplicate_replays(
    repository, transaction_input
):
    write, event = transaction_input()
    repository.persist(write, event)
    assert repository.latest("M1", "ORG_B") is None
    assert repository.latest_trace("M1", "ORG_B") is None
    with pytest.raises(DecisionNotFound):
        repository.persist(replace(write, organization_id="ORG_B"), event)
    assert table_counts(repository) == (1, 1, 1)


def test_id_reads_return_only_the_requested_evaluation_and_organization(
    repository, transaction_input
):
    write, event = transaction_input()
    saved = repository.persist(write, event)
    evaluation_id = saved["evaluationId"]

    assert repository.evaluation_by_id(evaluation_id, "ORG_A") == saved
    assert repository.trace_by_id(evaluation_id, "ORG_A") == saved["trace"]
    assert repository.evaluation_by_id(evaluation_id, "ORG_B") is None
    assert repository.trace_by_id(evaluation_id, "ORG_B") is None
    assert repository.evaluation_by_id(str(uuid.uuid4()), "ORG_A") is None
    assert repository.trace_by_id(str(uuid.uuid4()), "ORG_A") is None


def test_latest_and_trace_choose_the_same_newest_evaluation(repository, transaction_input):
    first, event1 = transaction_input()
    second, event2 = transaction_input(
        lambda body: body["contract"].update(autoReleaseAllowed=True)
    )
    repository.persist(first, event1)
    repository.persist(second, event2)
    latest = repository.latest("M1", "ORG_A")
    assert latest["evaluationId"] == second.result["evaluationId"]
    assert repository.latest_trace("M1", "ORG_A") == latest["trace"]


def test_outbox_failure_is_retried_and_success_marks_sent_without_a_second_event(
    repository, transaction_input
):
    write, event = transaction_input()
    repository.persist(write, event)

    def offline(_):
        raise OSError("Fake broker is unavailable")

    assert repository.relay_once(offline, lambda: False) == 0
    pending = repository.pending()
    assert len(pending) == 1 and pending[0].attempts == 1
    assert pending[0].sent_at is None
    published = []
    assert repository.relay_once(published.append, lambda: False) == 1
    assert published == [event]
    assert repository.pending() == []
    repository.persist(write, event)
    assert repository.relay_once(published.append, lambda: False) == 0
    assert table_counts(repository) == (1, 1, 1)


def test_outbox_keeps_order_and_stops_before_publishing(repository, transaction_input):
    first, event1 = transaction_input()
    second, event2 = transaction_input(
        lambda body: body["contract"].update(autoReleaseAllowed=True)
    )
    repository.persist(first, event1)
    repository.persist(second, event2)
    published = []
    assert repository.relay_once(published.append, lambda: True) == 0
    assert repository.relay_once(published.append, lambda: False) == 2
    assert [item["id"] for item in published] == [event1["id"], event2["id"]]


def test_postgres_database_error_in_the_trace_insert_rolls_back_the_evaluation_and_outbox(
    postgres_repository,
    transaction_input,
):
    repository = postgres_repository
    write, event = transaction_input()
    with repository._connect() as connection:
        connection.execute(
            repository._query(
                "ALTER TABLE {schema}.traces ADD CONSTRAINT injected_failure CHECK (false)"
            )
        )
    from app.domain.storage import StorageUnavailable

    with pytest.raises(StorageUnavailable):
        repository.persist(write, event)
    assert table_counts(repository) == (0, 0, 0)


def test_decision_digest_includes_the_persisted_id_but_not_volatile_fields(transaction_input):
    write, _ = transaction_input()
    data = copy.deepcopy(write.result)
    before = decision_digest(data)
    data["evaluatedAt"] = "2030-01-01T00:00:00Z"
    assert decision_digest(data) == before
    data["evaluationId"] = str(uuid.uuid4())
    assert decision_digest(data) != before
