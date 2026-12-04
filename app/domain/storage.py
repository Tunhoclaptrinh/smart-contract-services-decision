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


class RuleVersionConflict(Exception):
    def __init__(self, published: bool):
        self.published = published


class RuleVersionNotFound(Exception):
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
    def evaluation_by_id(self, evaluation_id: str, organization_id: str) -> dict | None: ...
    def trace_by_id(self, evaluation_id: str, organization_id: str) -> dict | None: ...
    def latest(self, milestone_id: str, organization_id: str) -> dict | None: ...
    def latest_trace(self, milestone_id: str, organization_id: str) -> dict | None: ...
    def pending(self) -> list[OutboxItem]: ...
    def relay_once(self, publish: Callable[[dict], None], stopped: Callable[[], bool]) -> int: ...


class DecisionRepository(EvaluationRepository, Protocol):
    def seed_rules(self, rows: list[dict]) -> None: ...
    def list_rules(self) -> list[dict]: ...
    def get_rule(self, identifier: str, version: str) -> dict | None: ...
    def create_rule(self, row: dict) -> dict: ...
    def publish_rule(
        self, identifier: str, version: str, validate: Callable[[dict], None], event: dict
    ) -> dict: ...


class MemoryEvaluationRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._relay_lock = threading.Lock()
        self._evaluations: dict[tuple[str, str, str], dict] = {}
        self._traces: dict[str, dict] = {}
        self._outbox: dict[str, OutboxItem] = {}
        self._rule_sets: dict[tuple[str, str], dict] = {}

    def initialize(self) -> None:
        pass

    def seed_rules(self, rows: list[dict]) -> None:
        with self._lock:
            for row in rows:
                self._rule_sets.setdefault((row["id"], row["version"]), json_copy(row))

    def list_rules(self) -> list[dict]:
        with self._lock:
            return [json_copy(self._rule_sets[key]) for key in sorted(self._rule_sets)]

    def get_rule(self, identifier: str, version: str) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._rule_sets.get((identifier, version)))

    def create_rule(self, row: dict) -> dict:
        with self._lock:
            key = row["id"], row["version"]
            if key in self._rule_sets:
                raise RuleVersionConflict(self._rule_sets[key]["status"] == "PUBLISHED")
            saved = json_copy(row)
            self._rule_sets[key] = saved
            return copy.deepcopy(saved)

    def publish_rule(
        self, identifier: str, version: str, validate: Callable[[dict], None], event: dict
    ) -> dict:
        with self._lock:
            row = self._rule_sets.get((identifier, version))
            if row is None:
                raise RuleVersionNotFound()
            if row["status"] == "PUBLISHED":
                raise RuleVersionConflict(True)
            validate(copy.deepcopy(row["scopes"]))
            saved = {**row, "status": "PUBLISHED", "publishedAt": event["occurredAt"]}
            outbox = dict(self._outbox)
            outbox[event["id"]] = OutboxItem(event["id"], json_copy(event))
            self._rule_sets[(identifier, version)] = saved
            self._outbox = outbox
            return copy.deepcopy(saved)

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

    def evaluation_by_id(self, evaluation_id: str, organization_id: str) -> dict | None:
        with self._lock:
            row = next(
                (item for item in self._evaluations.values() if item["id"] == evaluation_id),
                None,
            )
            if row is None or row["organizationId"] != organization_id:
                return None
            return copy.deepcopy(row["resultJson"])

    def trace_by_id(self, evaluation_id: str, organization_id: str) -> dict | None:
        with self._lock:
            row = next(
                (item for item in self._evaluations.values() if item["id"] == evaluation_id),
                None,
            )
            if row is None or row["organizationId"] != organization_id:
                return None
            trace = self._traces.get(evaluation_id)
            return copy.deepcopy(trace) if trace is not None else None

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

    @staticmethod
    def _rule_row(row):
        if row is None:
            return None
        return {
            **row,
            "createdAt": row["createdAt"].isoformat(),
            "publishedAt": row["publishedAt"].isoformat() if row["publishedAt"] else None,
        }

    def _insert_rule(self, connection, row):
        return connection.execute(
            self._query(
                "INSERT INTO {schema}.rule_sets "
                '(id,version,status,sha256,scopes,"createdAt","publishedAt") '
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id,version) DO NOTHING RETURNING *"
            ),
            (
                row["id"],
                row["version"],
                row["status"],
                row["sha256"],
                Jsonb(row["scopes"]),
                row["createdAt"],
                row["publishedAt"],
            ),
        ).fetchone()

    def seed_rules(self, rows: list[dict]) -> None:
        try:
            with self._connect() as connection:
                for row in rows:
                    self._insert_rule(connection, row)
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def list_rules(self) -> list[dict]:
        try:
            with self._connect() as connection:
                return [
                    self._rule_row(row)
                    for row in connection.execute(
                        self._query("SELECT * FROM {schema}.rule_sets ORDER BY id,version")
                    ).fetchall()
                ]
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def get_rule(self, identifier: str, version: str) -> dict | None:
        try:
            with self._connect() as connection:
                return self._rule_row(
                    connection.execute(
                        self._query("SELECT * FROM {schema}.rule_sets WHERE id=%s AND version=%s"),
                        (identifier, version),
                    ).fetchone()
                )
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def create_rule(self, row: dict) -> dict:
        try:
            with self._connect() as connection:
                saved = self._insert_rule(connection, row)
                if saved is None:
                    existing = connection.execute(
                        self._query(
                            "SELECT status FROM {schema}.rule_sets WHERE id=%s AND version=%s"
                        ),
                        (row["id"], row["version"]),
                    ).fetchone()
                    raise RuleVersionConflict(existing["status"] == "PUBLISHED")
                return self._rule_row(saved)
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def publish_rule(
        self, identifier: str, version: str, validate: Callable[[dict], None], event: dict
    ) -> dict:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    self._query(
                        "SELECT * FROM {schema}.rule_sets WHERE id=%s AND version=%s FOR UPDATE"
                    ),
                    (identifier, version),
                ).fetchone()
                if row is None:
                    raise RuleVersionNotFound()
                if row["status"] == "PUBLISHED":
                    raise RuleVersionConflict(True)
                validate(row["scopes"])
                saved = connection.execute(
                    self._query(
                        "UPDATE {schema}.rule_sets SET status='PUBLISHED',\"publishedAt\"=%s "
                        "WHERE id=%s AND version=%s RETURNING *"
                    ),
                    (event["occurredAt"], identifier, version),
                ).fetchone()
                connection.execute(
                    self._query("INSERT INTO {schema}.outbox (id,event) VALUES (%s,%s)"),
                    (event["id"], Jsonb(event)),
                )
                return self._rule_row(saved)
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

    def evaluation_by_id(self, evaluation_id: str, organization_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    self._query(
                        'SELECT "resultJson" AS value FROM {schema}.evaluations '
                        'WHERE id=%s AND "organizationId"=%s'
                    ),
                    (evaluation_id, organization_id),
                ).fetchone()
                return row["value"] if row else None
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

    def trace_by_id(self, evaluation_id: str, organization_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    self._query(
                        "SELECT t.trace AS value FROM {schema}.traces t "
                        'JOIN {schema}.evaluations e ON t."evaluationId"=e.id '
                        'WHERE e.id=%s AND e."organizationId"=%s'
                    ),
                    (evaluation_id, organization_id),
                ).fetchone()
                return row["value"] if row else None
        except psycopg.Error as exc:
            raise StorageUnavailable() from exc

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
