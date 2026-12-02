"""Unit tests never connect to inherited project databases or message brokers."""

import pytest


@pytest.fixture(autouse=True)
def isolate_external_services(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("BUS_URL", raising=False)
