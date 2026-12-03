"""Test fixtures — SQLite by default, PostgreSQL 16 when TEST_DATABASE_URL is set.

The deployment database is PostgreSQL 16. The suite still runs on SQLite so a
reviewer needs nothing installed, and on PostgreSQL when ``TEST_DATABASE_URL``
points at a server: the same tests, the same assertions, against the database
the order names. ``scripts/verify_postgres.sh`` runs both in one command; the
``postgres-verify`` workflow does it on the ``pgvector/pgvector:pg16`` image.

On PostgreSQL the schema is built by ``alembic upgrade head`` only — never
``create_all`` — so a table the migration forgets to create fails the run
instead of being papered over by the models.
"""

import datetime as dt
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models import Base

ROOT = Path(__file__).resolve().parents[1]

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
# Table names come from the metadata itself, so a rename can never leave a stale
# literal behind (the defect that forced the previous delivery back).
PG_TABLES = tuple(table.name for table in reversed(Base.metadata.sorted_tables))

# One URL for the app and Alembic: with a server URL in TEST_DATABASE_URL,
# DATABASE_URL must point at the same server, otherwise env.py would migrate
# SQLite while the fixtures truncate PostgreSQL.
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
else:
    os.environ.setdefault("DATABASE_URL", "sqlite://")

EVENT_ID = "00000000-0000-0000-0000-0000000000e1"


@pytest.fixture(scope="session")
def postgres_engine():
    """Bring the PostgreSQL schema up through Alembic once, when a server URL is given."""

    if not TEST_DATABASE_URL:
        yield None
        return

    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")
    engine = create_engine(TEST_DATABASE_URL, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def session(tmp_path, postgres_engine):
    if postgres_engine is None:
        engine = create_engine(f"sqlite:///{tmp_path / 'poc.db'}")
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            yield s
        engine.dispose()
        return
    with postgres_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {', '.join(PG_TABLES)} RESTART IDENTITY CASCADE"))
    with Session(postgres_engine) as s:
        yield s


@pytest.fixture()
def ids():
    return {
        "org": uuid.uuid4(),
        "site": uuid.uuid4(),
        "event": uuid.UUID(EVENT_ID),
        "member": uuid.uuid4(),
        "company": None,
    }


@pytest.fixture()
def event(ids):
    """The event id. No ``events`` row exists: the table belongs to the workbench team."""
    return ids["event"]


SNAPSHOT = {
    "name": "张伟（虚构）",
    "company": "星海精密制造（虚构）",
    "title": "采购经理",
    "answers": {"q1": "是"},
}

START = dt.datetime(2026, 11, 30, 10, 0, tzinfo=dt.timezone.utc)
