"""Confirmed AMQP publishing and a stoppable, retrying service-owned outbox relay."""

import asyncio
import logging
import threading
from typing import Protocol

import aio_pika

from .rule_sets import canonical
from .storage import EvaluationRepository

LOGGER = logging.getLogger(__name__)
EXCHANGE = "scw.events"


class Publisher(Protocol):
    def publish(self, event: dict) -> None: ...
    def close(self) -> None: ...


class AmqpPublisher:
    def __init__(self, url: str):
        self._url = url

    async def _publish(self, event: dict) -> None:
        connection = await aio_pika.connect(self._url, timeout=2)
        try:
            channel = await connection.channel(publisher_confirms=True)
            exchange = await channel.declare_exchange(
                EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True, timeout=2
            )
            await exchange.publish(
                aio_pika.Message(
                    canonical(event),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    message_id=event["id"],
                    type=event["type"],
                ),
                routing_key=event["type"],
                mandatory=False,
                timeout=2,
            )
        finally:
            await asyncio.wait_for(connection.close(), timeout=1)

    def publish(self, event: dict) -> None:
        async def bounded():
            await asyncio.wait_for(self._publish(event), timeout=3)

        asyncio.run(bounded())

    def close(self) -> None:
        # Each confirmed publish owns and closes its connection, including on cancellation.
        pass


class OutboxRelay:
    def __init__(self, repository: EvaluationRepository, publisher: Publisher, interval_ms: int):
        if interval_ms <= 0:
            raise ValueError("OUTBOX_INTERVAL_MS must be positive")
        self.repository, self.publisher = repository, publisher
        self.interval = interval_ms / 1000
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> int:
        try:
            return self.repository.relay_once(self.publisher.publish, self._stopped.is_set)
        except Exception:
            # Never log connection URLs, credentials or complete fact bundles.
            LOGGER.warning("Decision outbox unavailable; delivery will be retried")
            return 0

    def _run(self):
        try:
            while not self._stopped.is_set():
                self.tick()
                self._stopped.wait(self.interval)
        finally:
            self.publisher.close()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopped.clear()
        self._thread = threading.Thread(target=self._run, name="decision-outbox-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            if self._thread.is_alive():
                raise RuntimeError("Decision outbox relay did not stop")
            self._thread = None
