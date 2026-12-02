"""Relay confirmation, retry, lifecycle and isolation without a real project broker."""

import json
import threading
import time

from fastapi.testclient import TestClient
from test_evaluations import facts as facts
from test_storage import transaction_input as transaction_input

from app.domain import runtime
from app.domain.outbox import AmqpPublisher, OutboxRelay
from app.domain.storage import MemoryEvaluationRepository
from app.main import create_app


class FakePublisher:
    def __init__(self):
        self.published = []
        self.closed = False

    def publish(self, event):
        self.published.append(event)

    def close(self):
        self.closed = True


def test_publisher_declares_durable_topic_and_waits_for_broker_confirmation(
    monkeypatch, transaction_input
):
    calls = []

    class Exchange:
        async def publish(self, message, **kwargs):
            calls.append(("publish", (message, kwargs)))

    class Channel:
        async def declare_exchange(self, name, kind, **kwargs):
            calls.append(("exchange", (name, kind, kwargs)))
            return Exchange()

    class Connection:
        async def channel(self, **kwargs):
            calls.append(("channel", kwargs))
            return Channel()

        async def close(self):
            calls.append(("close", None))

    async def connect(*args, **kwargs):
        return Connection()

    import aio_pika

    monkeypatch.setattr(aio_pika, "connect", connect)
    publisher = AmqpPublisher("amqp://unused.invalid")
    _, event = transaction_input()
    publisher.publish(event)
    assert [name for name, _ in calls] == ["channel", "exchange", "publish", "close"]
    assert calls[0][1] == {"publisher_confirms": True}
    assert calls[1][1] == (
        "scw.events",
        aio_pika.ExchangeType.TOPIC,
        {"durable": True, "timeout": 2},
    )
    message, options = calls[2][1]
    assert options["routing_key"] == "decision.made"
    assert json.loads(message.body) == event
    assert message.delivery_mode == 2 and message.message_id == event["id"]
    publisher.close()


def test_relay_stops_cleanly_and_can_restart_without_leaving_a_thread(transaction_input):
    repository = MemoryEvaluationRepository()
    publisher = FakePublisher()
    repository.persist(*transaction_input())
    relay = OutboxRelay(repository, publisher, 5)
    relay.start()
    for _ in range(100):
        if publisher.published:
            break
        time.sleep(0.005)
    relay.stop()
    assert len(publisher.published) == 1 and publisher.closed
    relay.start()
    relay.stop()
    assert not any(t.name == "decision-outbox-relay" for t in threading.enumerate())


def test_broker_delay_does_not_hold_the_memory_evaluation_transaction(transaction_input):
    repository = MemoryEvaluationRepository()
    repository.persist(*transaction_input())
    entered, release = threading.Event(), threading.Event()

    class Slow(FakePublisher):
        def publish(self, event):
            entered.set()
            assert release.wait(2)
            super().publish(event)

    relay = OutboxRelay(repository, Slow(), 1000)
    relay.start()
    try:
        assert entered.wait(1)
        repository.persist(
            *transaction_input(lambda body: body["contract"].update(autoReleaseAllowed=True))
        )
        assert len(repository.pending()) == 2
    finally:
        release.set()
        relay.stop()


def test_lifespan_starts_no_relay_without_bus_and_stops_the_configured_one(monkeypatch):
    app = create_app()
    with TestClient(app):
        assert runtime.runtime_for(app).relay is None
    publisher = FakePublisher()
    monkeypatch.setenv("BUS_URL", "amqp://unused.invalid")
    monkeypatch.setenv("OUTBOX_INTERVAL_MS", "5")
    monkeypatch.setattr(runtime, "AmqpPublisher", lambda _: publisher)
    app = create_app()
    with TestClient(app):
        assert runtime.runtime_for(app).relay is not None
    assert publisher.closed
    assert not any(t.name == "decision-outbox-relay" for t in threading.enumerate())


def test_confirm_timeout_closes_connection_and_preserves_pending_event(
    monkeypatch, transaction_input
):
    import asyncio

    import aio_pika

    entered = threading.Event()
    closed = threading.Event()

    class Exchange:
        async def publish(self, *args, **kwargs):
            entered.set()
            await asyncio.sleep(30)

    class Channel:
        async def declare_exchange(self, *args, **kwargs):
            return Exchange()

    class Connection:
        async def channel(self, **kwargs):
            return Channel()

        async def close(self):
            closed.set()

    async def connect(*args, **kwargs):
        return Connection()

    monkeypatch.setattr(aio_pika, "connect", connect)
    repository = MemoryEvaluationRepository()
    repository.persist(*transaction_input())
    relay = OutboxRelay(repository, AmqpPublisher("amqp://unused.invalid"), 1000)
    relay.start()
    try:
        assert entered.wait(1)
    finally:
        relay.stop()
    assert closed.is_set()
    assert len(repository.pending()) == 1
    assert repository.pending()[0].attempts == 1
    assert not any(t.name == "decision-outbox-relay" for t in threading.enumerate())
