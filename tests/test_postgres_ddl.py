"""The migration rendered for PostgreSQL 16 — checked without a server.

The order's stack is PostgreSQL 16 / pgvector. Most of what makes this delivery
PostgreSQL-specific is in the DDL, and the DDL can be rendered offline:
``alembic upgrade head --sql`` against a ``postgresql+psycopg`` URL produces
exactly the statements the CI job runs on a real server. These tests therefore
run everywhere (no server, no psycopg installed) and fail loudly if the
migration stops producing the PostgreSQL objects the order asks for.

The live-server checks are in ``tests/test_postgres.py`` (skipped unless
``TEST_DATABASE_URL`` is set); ``scripts/verify_postgres.sh`` and
``.github/workflows/postgres-verify.yml`` run them on PostgreSQL 16.
"""

from __future__ import annotations

import io
import re

import pytest
from alembic import command
from alembic.config import Config

from conftest import ROOT

PG_URL = "postgresql+psycopg://reviewer:reviewer@127.0.0.1:5432/poc"


def render(direction: str = "upgrade") -> str:
    """Render the migration as PostgreSQL DDL, offline: no server, no DBAPI needed."""

    buffer = io.StringIO()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", PG_URL)
    config.output_buffer = buffer
    # env.py reads -x url, then DATABASE_URL, then alembic.ini; the runner of the suite may
    # have exported a SQLite DATABASE_URL, so the PostgreSQL URL is pinned for the duration.
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", PG_URL)
        if direction == "upgrade":
            command.upgrade(config, "head", sql=True)
        else:
            command.downgrade(config, "head:base", sql=True)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def upgrade_sql() -> str:
    return render("upgrade")


def test_the_partial_unique_index_survives_into_postgresql(upgrade_sql):
    """The rule that stops a second active signup must be a real partial index, not a CHECK."""

    assert "CREATE UNIQUE INDEX uq_event_signups_active" in upgrade_sql
    line = next(line for line in upgrade_sql.splitlines() if "uq_event_signups_active" in line and "CREATE" in line)
    assert "WHERE status IN ('pending_review','confirmed','waitlisted')" in line
    assert "deleted_at IS NULL" in line


def test_the_snapshot_column_is_jsonb_on_postgresql(upgrade_sql):
    assert "form_snapshot JSONB NOT NULL" in upgrade_sql
    assert "form_snapshot JSON " not in upgrade_sql


def test_identifiers_are_native_uuid_on_postgresql(upgrade_sql):
    assert "id UUID NOT NULL" in upgrade_sql
    assert "event_id UUID NOT NULL" in upgrade_sql
    assert "VARCHAR(36)" not in upgrade_sql


def test_timestamps_are_time_zone_aware(upgrade_sql):
    assert upgrade_sql.count("TIMESTAMP WITH TIME ZONE") >= 3 * 5


def test_the_unified_columns_are_on_all_three_tables(upgrade_sql):
    unified = ("id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at")
    for table in ("event_signups", "event_tickets", "event_checkins"):
        block = upgrade_sql.split(f"CREATE TABLE {table} (", 1)[1].split(");", 1)[0]
        missing = [column for column in unified if f"    {column} " not in block]
        assert not missing, (table, missing)


def test_the_check_constraints_and_uniques_reach_postgresql(upgrade_sql):
    assert "CONSTRAINT ck_event_signups_status CHECK (status IN (" in upgrade_sql
    assert "CONSTRAINT uq_event_checkins_signup_id UNIQUE (signup_id)" in upgrade_sql
    assert "CONSTRAINT uq_event_tickets_ticket_no UNIQUE (ticket_no)" in upgrade_sql
    assert "CONSTRAINT ck_event_tickets_ticket_no_length CHECK (length(ticket_no) = 12)" in upgrade_sql
    assert "CONSTRAINT ck_event_tickets_ticket_no_case CHECK (ticket_no = upper(ticket_no))" in upgrade_sql
    assert "CONSTRAINT ck_event_tickets_token_version CHECK (token_version >= 1)" in upgrade_sql
    assert "CONSTRAINT ck_event_checkins_method CHECK (method IN ('qr','manual'))" in upgrade_sql


def test_the_postgresql_only_parts_are_rendered(upgrade_sql):
    """A regex CHECK and a server-side default: both are PostgreSQL-only on purpose."""
    assert "ck_event_tickets_ticket_no_charset" in upgrade_sql
    assert "ticket_no ~ '^[A-Z0-9]{12}$'" in upgrade_sql
    for table in ("event_signups", "event_tickets", "event_checkins"):
        assert f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT gen_random_uuid()" in upgrade_sql


def test_the_revision_never_creates_the_events_table(upgrade_sql):
    """The workbench team owns ``events``; a stub here would collide with their migration.

    The only mention the revision may make of their table is the conditional foreign key
    (``to_regclass('events')`` + ``REFERENCES events (id)``), which is a reference, not a
    definition: nothing is created or dropped on their side.
    """
    assert "CREATE TABLE events" not in upgrade_sql
    assert "DROP TABLE events" not in render("downgrade")
    remaining = upgrade_sql
    for allowed in (
        r"IF to_regclass\('events'\) IS NOT NULL THEN",
        r"ADD CONSTRAINT fk_event_signups_event_id FOREIGN KEY \(event_id\) REFERENCES events \(id\);",
        r"ADD CONSTRAINT fk_event_checkins_event_id FOREIGN KEY \(event_id\) REFERENCES events \(id\);",
    ):
        remaining = re.sub(allowed, "", remaining)
    # With the three allowed statements removed, no reference to their table may be left.
    assert "events" not in remaining.replace("event_signups", "").replace("event_tickets", "").replace(
        "event_checkins", ""
    ), remaining


def test_the_indexes_the_order_asks_for_are_rendered(upgrade_sql):
    assert "CREATE INDEX ix_event_signups_event_status_seq ON event_signups (event_id, status, waitlist_seq)" in upgrade_sql
    assert "CREATE INDEX ix_event_signups_member_id ON event_signups (member_id)" in upgrade_sql


def test_the_downgrade_drops_everything_it_created():
    down = render("downgrade")
    for statement in (
        "DROP INDEX uq_event_signups_active",
        "DROP INDEX ix_event_signups_event_status_seq",
        "DROP INDEX ix_event_signups_member_id",
        "DROP INDEX ix_event_checkins_event_checked_in",
        "DROP TABLE event_checkins",
        "DROP TABLE event_tickets",
        "DROP TABLE event_signups",
    ):
        assert statement in down
    assert "DROP TABLE events" not in down


def test_the_ci_workflow_targets_the_pg16_image():
    """The workflow that produces the PostgreSQL 16 evidence after the award must stay on PG 16."""

    workflow = (ROOT / ".github" / "workflows" / "postgres-verify.yml").read_text(encoding="utf-8")
    assert "pgvector/pgvector:pg16" in workflow
    assert "upgrade head" in workflow
    assert "downgrade base" in workflow
    assert "alembic" in workflow and "check" in workflow
    assert "scripts/verify_postgres.sh" in workflow
    assert "TEST_DATABASE_URL" in workflow
