"""Run the whole suite against PostgreSQL instead of SQLite by setting TEST_POSTGRES_URL, for example

    TEST_POSTGRES_URL=postgresql://postgres:postgres@localhost:5432/postgres pytest

Every test then starts from an empty database. Without the variable, tests use in-memory SQLite.
"""
import os

import pytest

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")


@pytest.fixture(autouse=True)
def _postgres_when_asked(monkeypatch):
    if not POSTGRES_URL:
        yield
        return
    import psycopg

    from app.store import Store

    with psycopg.connect(POSTGRES_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")

    original = Store.__init__

    def init(self, path=None, user_id=0):
        original(self, POSTGRES_URL if path in (None, ":memory:") else path, user_id)

    monkeypatch.setattr(Store, "__init__", init)
    yield
