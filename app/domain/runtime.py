"""Per-application resources, owned by the business router's lifespan."""

import asyncio
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, Request

from app.config import settings

from .outbox import AmqpPublisher, OutboxRelay
from .storage import EvaluationRepository, MemoryEvaluationRepository, PostgresEvaluationRepository

_CREATION_LOCK = threading.Lock()


@dataclass
class Runtime:
    repository: EvaluationRepository
    relay: OutboxRelay | None


def runtime_for(app: FastAPI) -> Runtime:
    with _CREATION_LOCK:
        current = getattr(app.state, "decision_runtime", None)
        if current is not None:
            return current
        config = settings()
        repository: EvaluationRepository = (
            PostgresEvaluationRepository(config.database_url, config.pg_schema)
            if config.database_url
            else MemoryEvaluationRepository()
        )
        relay = (
            OutboxRelay(repository, AmqpPublisher(config.bus_url), config.outbox_interval_ms)
            if config.bus_url
            else None
        )
        current = Runtime(repository, relay)
        app.state.decision_runtime = current
        return current


def evaluation_repository(request: Request) -> EvaluationRepository:
    return runtime_for(request.app).repository


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = runtime_for(app)
    await asyncio.to_thread(runtime.repository.initialize)
    if runtime.relay:
        runtime.relay.start()
    try:
        yield
    finally:
        if runtime.relay:
            await asyncio.to_thread(runtime.relay.stop)
