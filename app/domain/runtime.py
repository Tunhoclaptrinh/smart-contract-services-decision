"""Per-application resources, owned by the business router's lifespan."""

import asyncio
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, Request

from app.config import settings

from .outbox import AmqpPublisher, OutboxRelay
from .rule_sets import DatabaseRuleSetStore, FileRuleSetStore
from .storage import DecisionRepository, MemoryEvaluationRepository, PostgresEvaluationRepository

_CREATION_LOCK = threading.Lock()


@dataclass
class Runtime:
    repository: DecisionRepository
    relay: OutboxRelay | None
    rule_sets: DatabaseRuleSetStore


def runtime_for(app: FastAPI) -> Runtime:
    with _CREATION_LOCK:
        current = getattr(app.state, "decision_runtime", None)
        if current is not None:
            return current
        config = settings()
        repository: DecisionRepository = (
            PostgresEvaluationRepository(config.database_url, config.pg_schema)
            if config.database_url
            else MemoryEvaluationRepository()
        )
        relay = (
            OutboxRelay(repository, AmqpPublisher(config.bus_url), config.outbox_interval_ms)
            if config.bus_url
            else None
        )
        current = Runtime(repository, relay, DatabaseRuleSetStore(repository))
        app.state.decision_runtime = current
        return current


def evaluation_repository(request: Request) -> DecisionRepository:
    return runtime_for(request.app).repository


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = runtime_for(app)
    await asyncio.to_thread(runtime.repository.initialize)
    await asyncio.to_thread(runtime.repository.seed_rules, FileRuleSetStore().seed_rows())
    await asyncio.to_thread(runtime.rule_sets.preload)
    if runtime.relay:
        runtime.relay.start()
    try:
        yield
    finally:
        if runtime.relay:
            await asyncio.to_thread(runtime.relay.stop)
