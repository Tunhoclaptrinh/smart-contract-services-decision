"""Service-owned evaluation, trace and outbox transactions; no shared chassis changes."""

import copy
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def json_copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


class StorageUnavailable(Exception):
    pass


class DecisionNotFound(Exception):
    pass


@dataclass(frozen=True)
class EvaluationWrite:
    result: dict
    facts: dict
    organization_id: str
    actor: dict

    @property
    def key(self) -> tuple[str, str, str]:
        reproducibility = self.result["reproducibility"]
        reference = reproducibility["ruleSet"]
        return reference["id"], reference["version"], reproducibility["factsSha256"]

    def row(self) -> dict:
        result = self.result
        reference = result["reproducibility"]["ruleSet"]
        return {
            "id": result["evaluationId"],
            "milestoneId": result["milestoneId"],
            "contractId": result["contractId"],
            "organizationId": self.organization_id,
            "ruleSetId": reference["id"],
            "ruleSetVersion": reference["version"],
            "ruleSetSha256": reference["sha256"],
            "factsSha256": result["reproducibility"]["factsSha256"],
            "decisionSha256": result["reproducibility"]["decisionSha256"],
            "decision": result["decision"],
            **result["amounts"],
            "legalWarning": result.get("legalWarning", False),
            "confidence": json_copy(result["confidence"]),
            "factsJson": json_copy(self.facts),
            "resultJson": json_copy(result),
            "createdAt": datetime.fromisoformat(result["evaluatedAt"]),
            "actor": json_copy(self.actor),
        }


@dataclass(frozen=True)
class OutboxItem:
    id: str
    event: dict
    attempts: int = 0
    sent_at: datetime | None = None


class EvaluationRepository(Protocol):
    def initialize(self) -> None: ...
    def persist(self, write: EvaluationWrite, event: dict) -> dict: ...
    def latest(self, milestone_id: str, organization_id: str) -> dict | None: ...
    def latest_trace(self, milestone_id: str, organization_id: str) -> dict | None: ...
    def pending(self) -> list[OutboxItem]: ...
    def relay_once(self, publish: Callable[[dict], None], stopped: Callable[[], bool]) -> int: ...


class MemoryEvaluationRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._relay_lock = threading.Lock()
        self._evaluations: dict[tuple[str, str, str], dict] = {}
        self._traces: dict[str, dict] = {}
        self._outbox: dict[str, OutboxItem] = {}

    def initialize(self) -> None:
        pass

    def persist(self, write: EvaluationWrite, event: dict) -> dict:
        with self._lock:
            existing = self._evaluations.get(write.key)
            if existing:
                if existing["organizationId"] != write.organization_id:
                    raise DecisionNotFound()
                return copy.deepcopy(existing["resultJson"])
            # Prepare all three tables before committing any of them.
            evaluations = dict(self._evaluations)
            evaluations[write.key] = write.row()
            traces = dict(self._traces)
            traces[write.result["evaluationId"]] = json_copy(write.result["trace"])
            outbox = dict(self._outbox)
            outbox[event["id"]] = OutboxItem(event["id"], json_copy(event))
            self._evaluations, self._traces, self._outbox = evaluations, traces, outbox
            return copy.deepcopy(evaluations[write.key]["resultJson"])

    def _latest(self, milestone_id, organization_id):
        rows = [
            row
            for row in self._evaluations.values()
            if row["milestoneId"] == milestone_id and row["organizationId"] == organization_id
        ]
        return max(rows, key=lambda row: (row["createdAt"], row["id"])) if rows else None

    def latest(self, milestone_id: str, organization_id: str) -> dict | None:
        with self._lock:
            row = self._latest(milestone_id, organization_id)
            return copy.deepcopy(row["resultJson"]) if row else None

    def latest_trace(self, milestone_id: str, organization_id: str) -> dict | None:
        with self._lock:
            row = self._latest(milestone_id, organization_id)
            return copy.deepcopy(self._traces.get(row["id"])) if row else None

    def pending(self) -> list[OutboxItem]:
        with self._lock:
            return copy.deepcopy(
                sorted(
                    [row for row in self._outbox.values() if row.sent_at is None],
                    key=lambda row: (datetime.fromisoformat(row.event["occurredAt"]), row.id),
                )[:100]
            )

    def relay_once(self, publish: Callable[[dict], None], stopped: Callable[[], bool]) -> int:
        if not self._relay_lock.acquire(blocking=False):
            return 0
        sent = 0
        try:
            for row in self.pending():
                if stopped():
                    break
                try:
                    publish(row.event)
                except Exception:
                    with self._lock:
                        self._outbox[row.id] = OutboxItem(row.id, row.event, row.attempts + 1)
                    break
                with self._lock:
                    self._outbox[row.id] = OutboxItem(
                        row.id, row.event, row.attempts, datetime.now(UTC)
                    )
                sent += 1
            return sent
        finally:
            self._relay_lock.release()


class PostgresEvaluationRepository:
    def __init__(self, database_url: str, schema: str):
        self.database_url, self.schema = database_url, schema

    def _connect(self):
        return psycopg.connect(
            self.database_url,
            connect_timeout=2,
            row_factory=dict_row,
            options="-c statement_timeout=3000 -c lock_timeout=3000",
        )

    def _query(self, text):
        return sql.SQL(text).format(schema=sql.Identifier(self.schema))

    def initialize(self) -> None:
        try:
            with self._connect() as connection:
                connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s))",
                    (self.schema + ":decision-migrations",),
                )
                directory = Path(__file__).with_name("migrations")
                paths = sorted(directory.glob("*.sql"))
                if not paths:
                    raise RuntimeError("Decision migrations are missing from the installed package")
                for path in paths:
                    connection.execute(self._query(path.read_text("utf-8")))
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def persist(self, write: EvaluationWrite, event: dict) -> dict:
        values = write.row()
        for key in ["confidence", "factsJson", "resultJson", "actor"]:
            values[key] = Jsonb(values[key])
        columns = list(values)
        query = sql.SQL(
            "INSERT INTO {schema}.evaluations ({columns}) VALUES ({values}) "
            'ON CONFLICT ("ruleSetId", "ruleSetVersion", "factsSha256") '
            "DO NOTHING RETURNING id"
        ).format(
            schema=sql.Identifier(self.schema),
            columns=sql.SQL(",").join(map(sql.Identifier, columns)),
            values=sql.SQL(",").join(map(sql.Placeholder, columns)),
        )
        try:
            with self._connect() as connection:
                inserted = connection.execute(query, values).fetchone()
                if not inserted:
                    existing = connection.execute(
                        self._query(
                            'SELECT "organizationId", "resultJson" FROM {schema}.evaluations '
                            'WHERE "ruleSetId"=%s AND "ruleSetVersion"=%s AND "factsSha256"=%s'
                        ),
                        write.key,
                    ).fetchone()
                    if not existing or existing["organizationId"] != write.organization_id:
                        raise DecisionNotFound()
                    return existing["resultJson"]
                connection.execute(
                    self._query(
                        'INSERT INTO {schema}.traces ("evaluationId", trace) VALUES (%s,%s)'
                    ),
                    (write.result["evaluationId"], Jsonb(write.result["trace"])),
                )
                connection.execute(
                    self._query("INSERT INTO {schema}.outbox (id,event) VALUES (%s,%s)"),
                    (event["id"], Jsonb(event)),
                )
                return json_copy(write.result)
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def _latest_value(self, milestone_id, organization_id, trace=False):
        query = (
            'SELECT "resultJson" AS value FROM {schema}.evaluations '
            'WHERE "milestoneId"=%s AND "organizationId"=%s '
            'ORDER BY "createdAt" DESC,id DESC LIMIT 1'
        )
        if trace:
            query = (
                "SELECT t.trace AS value FROM {schema}.traces t JOIN "
                '(SELECT id FROM {schema}.evaluations WHERE "milestoneId"=%s '
                'AND "organizationId"=%s ORDER BY "createdAt" DESC,id DESC LIMIT 1) e '
                'ON t."evaluationId"=e.id'
            )
        try:
            with self._connect() as connection:
                row = connection.execute(
                    self._query(query), (milestone_id, organization_id)
                ).fetchone()
                return row["value"] if row else None
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def latest(self, milestone_id: str, organization_id: str) -> dict | None:
        return self._latest_value(milestone_id, organization_id)

    def latest_trace(self, milestone_id: str, organization_id: str) -> dict | None:
        return self._latest_value(milestone_id, organization_id, trace=True)

    def pending(self) -> list[OutboxItem]:
        try:
            with self._connect() as connection:
                return self._pending(connection)
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def _pending(self, connection):
        rows = connection.execute(
            self._query(
                'SELECT id,event,attempts,"sentAt" FROM {schema}.outbox WHERE "sentAt" IS NULL '
                "ORDER BY (event->>'occurredAt')::timestamptz,id LIMIT 100 FOR UPDATE SKIP LOCKED"
            )
        ).fetchall()
        return [
            OutboxItem(str(row["id"]), row["event"], row["attempts"], row["sentAt"]) for row in rows
        ]

    def relay_once(self, publish: Callable[[dict], None], stopped: Callable[[], bool]) -> int:
        sent = 0
        try:
            with self._connect() as connection:
                locked = connection.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked",
                    (self.schema + ":decision-outbox",),
                ).fetchone()
                if not locked["locked"]:
                    return 0
                for row in self._pending(connection):
                    if stopped():
                        break
                    try:
                        publish(row.event)
                    except Exception:
                        connection.execute(
                            self._query(
                                "UPDATE {schema}.outbox SET attempts=attempts+1 WHERE id=%s"
                            ),
                            (row.id,),
                        )
                        break
                    connection.execute(
                        self._query('UPDATE {schema}.outbox SET "sentAt"=%s WHERE id=%s'),
                        (datetime.now(UTC), row.id),
                    )
                    sent += 1
            return sent
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc
