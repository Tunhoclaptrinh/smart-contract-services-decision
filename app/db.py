"""Database access (PostgreSQL, the service's own database).

Each call opens a short connection; swap for a pool when the service grows. Tables are created by
the service's own migrations.
"""

import time

from .config import settings


def ping() -> float | None:
    """Round trip to the database in ms, None when no database is configured; raises when down."""
    url = settings().database_url
    if not url:
        return None
    import psycopg

    started = time.perf_counter()
    with psycopg.connect(url, connect_timeout=2) as conn:
        conn.execute("SELECT 1")
    return round((time.perf_counter() - started) * 1000, 1)
