"""Settings from the environment (12-factor). Same variable names as the Node services."""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    service_name: str = field(default_factory=lambda: os.getenv("SERVICE_NAME", "decision"))
    port: int = field(
        default_factory=lambda: int(os.getenv("API_PORT") or os.getenv("PORT") or 3006)
    )
    database_url: str | None = field(default_factory=lambda: os.getenv("DATABASE_URL") or None)
    pg_schema: str = field(default_factory=lambda: os.getenv("PG_SCHEMA", "decision"))
    max_contract_vnd: int = field(
        default_factory=lambda: int(os.getenv("MAX_CONTRACT_VND", "100000000000"))
    )
    bus_url: str | None = field(default_factory=lambda: os.getenv("BUS_URL") or None)
    outbox_interval_ms: int = field(
        default_factory=lambda: int(os.getenv("OUTBOX_INTERVAL_MS", "1000"))
    )
    # Token verification: identity's public key (PEM) and/or its JWKS endpoint.
    jwt_public_key: str | None = field(
        default_factory=lambda: (os.getenv("JWT_PUBLIC_KEY") or "").replace("\\n", "\n") or None
    )
    jwks_url: str | None = field(default_factory=lambda: os.getenv("JWKS_URL") or None)
    web_origin: list[str] = field(
        default_factory=lambda: [o for o in os.getenv("WEB_ORIGIN", "").split(",") if o]
    )


def settings() -> Settings:
    return Settings()
