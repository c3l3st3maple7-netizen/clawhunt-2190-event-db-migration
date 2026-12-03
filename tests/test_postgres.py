"""PostgreSQL 16 checks — the database the order names.

Run the whole suite against a server with ``scripts/verify_postgres.sh`` (or the
``postgres-verify`` GitHub workflow). These tests are skipped when
``TEST_DATABASE_URL`` is not set, so a reviewer without a server still gets a
green run and can see exactly which checks wait for one.

What they prove, and why each needs a real server rather than SQLite:

* the schema was built by the Alembic migration and every table in the model
  metadata exists — names read from ``Base.metadata`` itself, so a rename cannot
  leave a stale literal behind;
* ``alembic check`` reports no new operations *on PostgreSQL*, the database the
  deployment runs;
* ``downgrade base`` leaves nothing behind (tables, indexes, constraints) and the
  next ``upgrade head`` rebuilds the same schema;
* ``form_snapshot`` is a real ``jsonb`` column and is queried with JSONB operators;
* UUID columns are native ``uuid``;
* the partial unique index carries its ``WHERE`` predicate, and it holds under two
  concurrent transactions, not only in a sequential test;
* ``events`` may exist before the revision (workbench team's table, either merge
  order) and the revision never creates or drops it — when it is there, the two
  ``event_id`` foreign keys are added in the same upgrade;
* a row inserted by raw SQL without ``id`` still gets one (``gen_random_uuid()``).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, EventCheckin, EventSignup, EventTicket, SignupStatus, new_ticket_no
from conftest import SNAPSHOT, TEST_DATABASE_URL

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="set TEST_DATABASE_URL to a PostgreSQL server to run the PostgreSQL checks",
)

ROOT = Path(__file__).resolve().parents[1]
EXPECT_REVISION = "31b663ebd386"

# The CI job runs on pgvector/pgvector:pg16. A reviewer pointing the suite at another
# major can say so with EXPECT_PG_MAJOR=18 rather than editing the test.
EXPECTED_MAJOR = os.environ.get("EXPECT_PG_MAJOR", "16")


# ------------------------------------------------------------------ helpers
def alembic(*args: str, url: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, capture_output=True, text=True
    )


def temp_database(prefix: str):
    """Create a throwaway database beside TEST_DATABASE_URL and return (name, url).

    Used for the tests that destroy the schema (``downgrade base``) or need a
    different starting point (``events`` already present). Skipped when the
    server user may not create databases.

    The URL is assembled by hand rather than with ``render_as_string``: that
    percent-escapes a unix-socket ``host`` and ConfigParser (behind alembic.ini)
    reads ``%`` as interpolation. ``make_url`` already gives decoded parts.
    """
    url = make_url(TEST_DATABASE_URL)
    name = f"event_domain_{prefix}_{os.getpid()}"
    admin_url = url.set(database="postgres")
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as exc:  # noqa: BLE001 - permission/feature probe
        pytest.skip(f"cannot create a temporary database: {exc}")
    finally:
        engine.dispose()

    credentials = url.username or ""
    if url.password:
        credentials += f":{url.password}"
    authority = f"{credentials}@" if credentials else ""
    authority += url.host or ""
    if url.port:
        authority += f":{url.port}"
    query = "&".join(f"{key}={value}" for key, value in url.query.items())
    rendered = f"{url.drivername}://{authority}/{name}" + (f"?{query}" if query else "")
    return name, rendered


def drop_database(name: str):
    url = make_url(TEST_DATABASE_URL)
    engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        engine.dispose()


def signup(ids, status="confirmed", **overrides):
    values = dict(
        event_id=ids["event"],
        member_id=ids["member"],
        status=status,
        form_snapshot=SNAPSHOT,
        org_id=ids["org"],
        site_id=ids["site"],
    )
    values.update(overrides)
    return EventSignup(**values)


def catalog(engine):
    """Every object the revision could leave behind, as sorted text lines."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                select 'table:' || c.relname
                  from pg_class c join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and c.relkind = 'r' and c.relname <> 'alembic_version'
                union all
                select 'index:' || c.relname
                  from pg_class c join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and c.relkind = 'i'
                   and c.relname not like 'alembic_version%'
                union all
                select 'constraint:' || con.conname
                  from pg_constraint con join pg_namespace n on n.oid = con.connamespace
                 where n.nspname = 'public' and con.conrelid not in (select oid from pg_class where relname = 'alembic_version')
                union all
                select 'sequence:' || c.relname
                  from pg_class c join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'public' and c.relkind = 'S'
                union all
                select 'type:' || t.typname
                  from pg_type t join pg_namespace n on n.oid = t.typnamespace
                 where n.nspname = 'public' and t.typtype = 'e'
                """
            )
        ).fetchall()
    return sorted(row[0] for row in rows)


# ------------------------------------------------------------------ server / schema
def test_the_server_is_postgresql_16(postgres_engine):
    with postgres_engine.connect() as connection:
        version = connection.execute(text("show server_version")).scalar_one()
        numeric = connection.execute(text("show server_version_num")).scalar_one()
    assert version.startswith(f"{EXPECTED_MAJOR}."), version
    assert numeric.startswith(EXPECTED_MAJOR), numeric


def test_the_migration_built_every_table_in_the_metadata(postgres_engine):
    expected = set(Base.metadata.tables)
    with postgres_engine.connect() as connection:
        version = connection.execute(text("select version_num from alembic_version")).scalar_one()
        tables = {
            row[0]
            for row in connection.execute(
                text(
                    "select table_name from information_schema.tables "
                    "where table_schema = 'public' and table_name <> 'alembic_version'"
                )
            ).fetchall()
        }
    assert version == EXPECT_REVISION
    # subset, not equality: the customer database may legitimately already carry the
    # workbench team's `events` table (and other platform tables). What matters is that
    # every table in this metadata was created by the revision; that the revision creates
    # nothing else is asserted on a throwaway database below and in the offline DDL test.
    assert expected <= tables, {"missing": sorted(expected - tables)}


def test_the_three_tables_carry_the_seven_unified_columns_in_the_catalogue(postgres_engine):
    with postgres_engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                select table_name, column_name, data_type, is_nullable, column_default
                  from information_schema.columns
                 where table_schema = 'public'
                   and table_name in ('event_signups','event_tickets','event_checkins')
                   and column_name in ('id','org_id','site_id','created_at','created_by','updated_at','deleted_at')
                """
            )
        ).fetchall()
    by_table: dict[str, dict[str, tuple[str, str, str | None]]] = {}
    for table, column, data_type, nullable, default in rows:
        by_table.setdefault(table, {})[column] = (data_type, nullable, default)

    assert set(by_table) == {"event_signups", "event_tickets", "event_checkins"}
    for table, columns in by_table.items():
        assert set(columns) == {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}, table
        assert columns["id"][0] == "uuid" and columns["id"][2] == "gen_random_uuid()"
        assert columns["org_id"][0] == "uuid" and columns["site_id"][0] == "uuid"
        assert columns["created_at"][0] == "timestamp with time zone"
        assert columns["updated_at"][0] == "timestamp with time zone"
        assert columns["deleted_at"][0] == "timestamp with time zone" and columns["deleted_at"][1] == "YES"
        assert columns["created_by"][1] == "NO"


def test_the_snapshot_column_is_jsonb_and_holds_a_queryable_object(postgres_engine, session, ids):
    session.add(signup(ids))
    session.commit()
    with postgres_engine.connect() as connection:
        data_type = connection.execute(
            text(
                "select data_type from information_schema.columns "
                "where table_schema = 'public' and table_name = 'event_signups' and column_name = 'form_snapshot'"
            )
        ).scalar_one()
        values = connection.execute(
            text(
                "select form_snapshot->>'title' as title, "
                "jsonb_typeof(form_snapshot) as payload_type, "
                "jsonb_typeof(form_snapshot->'answers') as answers_type "
                "from event_signups"
            )
        ).one()
    assert data_type == "jsonb"
    assert values[0] == "采购经理"
    assert values[1] == "object" and values[2] == "object"


def test_identifiers_are_native_uuid(postgres_engine):
    with postgres_engine.connect() as connection:
        types = dict(
            connection.execute(
                text(
                    "select column_name, data_type from information_schema.columns "
                    "where table_schema = 'public' and table_name = 'event_signups' "
                    "and column_name in ('id', 'org_id', 'event_id', 'member_id')"
                )
            ).fetchall()
        )
    assert types == {"id": "uuid", "org_id": "uuid", "event_id": "uuid", "member_id": "uuid"}


def test_event_id_references_events_only_when_that_table_exists(postgres_engine):
    """The workbench team owns ``events``: this revision must not depend on it.

    This database was migrated before their table existed, so ``event_id`` is a plain
    uuid and the only foreign keys are the three inside this delivery. The companion test
    below proves the two ``event_id`` keys appear the moment their table is there.
    """
    with postgres_engine.connect() as connection:
        targets = {
            tuple(row)
            for row in connection.execute(
                text(
                    """
                    select conrelid::regclass::text, conname, confrelid::regclass::text
                      from pg_constraint
                     where contype = 'f' and connamespace = 'public'::regnamespace
                    """
                )
            ).fetchall()
        }
    assert targets == {
        ("event_tickets", "fk_event_tickets_signup_id", "event_signups"),
        ("event_checkins", "fk_event_checkins_signup_id", "event_signups"),
        ("event_checkins", "fk_event_checkins_ticket_id", "event_tickets"),
    }, targets


def test_the_partial_unique_index_is_created_with_its_predicate(postgres_engine):
    with postgres_engine.connect() as connection:
        definition = connection.execute(
            text("select indexdef from pg_indexes where schemaname = 'public' and indexname = 'uq_event_signups_active'")
        ).scalar_one()
    assert definition.startswith("CREATE UNIQUE INDEX")
    assert "WHERE" in definition
    for status in ("pending_review", "confirmed", "waitlisted"):
        assert f"'{status}'" in definition
    assert "'rejected'" not in definition and "'cancelled'" not in definition
    assert "deleted_at IS NULL" in definition


def test_the_indexes_the_order_asks_for_exist(postgres_engine):
    with postgres_engine.connect() as connection:
        names = {
            row[0]
            for row in connection.execute(
                text("select indexname from pg_indexes where schemaname = 'public'")
            ).fetchall()
        }
    assert {
        "uq_event_signups_active",
        "ix_event_signups_event_status_seq",
        "uq_event_tickets_signup_id",
        "uq_event_tickets_ticket_no",
        "uq_event_checkins_signup_id",
    } <= names


# ------------------------------------------------------------------ constraints that need the server
def test_the_database_refuses_a_second_active_signup_and_allows_one_after_cancel(session, ids):
    session.add(signup(ids))
    session.commit()

    session.add(signup(ids))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    first = session.query(EventSignup).one()
    first.status = SignupStatus.cancelled
    session.commit()
    session.add(signup(ids))
    session.commit()
    assert session.query(EventSignup).count() == 2


def test_two_concurrent_submissions_leave_exactly_one_active_signup(postgres_engine, session, ids):
    """The race the index exists for: two taps at the same moment, one seat."""
    assert session.query(EventSignup).count() == 0
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def submit() -> None:
        with Session(postgres_engine) as s:
            s.add(signup(ids))
            barrier.wait(timeout=30)
            try:
                s.commit()
                outcomes.append("committed")
            except IntegrityError:
                s.rollback()
                outcomes.append("rejected")

    threads = [threading.Thread(target=submit, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(outcomes) == ["committed", "rejected"], outcomes
    with Session(postgres_engine) as check:
        assert check.query(EventSignup).count() == 1


def test_the_database_refuses_a_second_checkin_for_one_signup(session, ids):
    row = signup(ids)
    session.add(row)
    session.commit()
    session.add(EventCheckin(event_id=ids["event"], signup_id=row.id, method="qr", org_id=ids["org"], site_id=ids["site"]))
    session.commit()

    session.add(EventCheckin(event_id=ids["event"], signup_id=row.id, method="manual", org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_one_ticket_per_signup_and_a_twelve_character_number(session, ids):
    row = signup(ids)
    session.add(row)
    session.commit()
    session.add(EventTicket(signup_id=row.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"]))
    session.commit()

    session.add(EventTicket(signup_id=row.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    other = signup(ids, member_id=uuid.uuid4())
    session.add(other)
    session.commit()
    session.add(EventTicket(signup_id=other.id, ticket_no="SHORT", org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


@pytest.mark.parametrize("value", ["abc123xyz789", "ABC-23XYZ789", "ABC 23XYZ789", "ABC123XYZ78!", "ＡＢＣ123XYZ78"])
def test_the_deployment_also_refuses_punctuation_and_lowercase(session, ids, value):
    """The PostgreSQL-only regex CHECK: length + upper() alone would let these through."""
    row = signup(ids)
    session.add(row)
    session.commit()
    session.add(EventTicket(signup_id=row.id, ticket_no=value, org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_a_signup_with_a_ticket_cannot_be_deleted_out_from_under_it(session, ids):
    row = signup(ids)
    session.add(row)
    session.commit()
    session.add(EventTicket(signup_id=row.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"]))
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(text("delete from event_signups where id = :id"), {"id": str(row.id)})
        session.commit()
    session.rollback()


def test_a_raw_insert_without_id_still_gets_one(postgres_engine, session, ids):
    with postgres_engine.begin() as connection:
        identifiers = connection.execute(
            text(
                """
                insert into event_signups (org_id, site_id, event_id, member_id, status, form_snapshot)
                values (:org, :site, :event, :member, 'pending_review', '{"name":"虚构"}'::jsonb)
                returning id, created_at, created_by
                """
            ),
            {
                "org": str(ids["org"]),
                "site": str(ids["site"]),
                "event": str(ids["event"]),
                "member": str(ids["member"]),
            },
        ).one()
    assert isinstance(identifiers[0], uuid.UUID)
    assert identifiers[1] is not None
    assert identifiers[2] == "system"


def test_an_unknown_status_is_still_refused_by_the_check_when_raw_sql_is_used(postgres_engine):
    with pytest.raises(IntegrityError):
        with postgres_engine.begin() as connection:
            connection.execute(
                text(
                    """
                    insert into event_signups (org_id, site_id, event_id, member_id, status, form_snapshot)
                    values (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'approved', '{}'::jsonb)
                    """
                )
            )


# ------------------------------------------------------------------ migration lifecycle
def test_alembic_check_finds_no_new_operations_on_postgresql():
    result = alembic("check", url=TEST_DATABASE_URL)
    assert result.returncode == 0, result.stderr
    assert "No new upgrade operations detected" in (result.stdout + result.stderr)


def test_downgrade_base_leaves_no_object_behind_and_upgrade_rebuilds_it():
    name, url = temp_database("lifecycle")
    try:
        assert alembic("upgrade", "head", url=url).returncode == 0
        engine = create_engine(url, future=True)
        with engine.connect() as connection:
            built = catalog(engine)
            version = connection.execute(text("select version_num from alembic_version")).scalar_one()
        assert version == EXPECT_REVISION
        assert any(line.startswith("table:event_signups") for line in built)
        assert any(line.startswith("index:uq_event_signups_active") for line in built)
        assert any(line.startswith("constraint:ck_event_tickets_ticket_no_charset") for line in built)
        # On an empty database the revision creates its three tables and nothing else.
        assert [line for line in built if line.startswith("table:")] == [
            "table:event_checkins",
            "table:event_signups",
            "table:event_tickets",
        ]

        result = alembic("downgrade", "base", url=url)
        assert result.returncode == 0, result.stderr
        left = catalog(engine)
        assert left == [], left
        with engine.connect() as connection:
            stamped = connection.execute(text("select count(*) from alembic_version")).scalar_one()
        assert stamped == 0

        assert alembic("upgrade", "head", url=url).returncode == 0
        assert catalog(engine) == built
        engine.dispose()
    finally:
        drop_database(name)


def test_the_revision_applies_after_the_events_table_already_exists():
    """Either merge order must work: the workbench team's events table first, ours second."""
    name, url = temp_database("order")
    try:
        engine = create_engine(url, future=True)
        stub = (ROOT / "scripts" / "events_stub.sql").read_text(encoding="utf-8")
        with engine.begin() as connection:
            connection.exec_driver_sql(stub)
        before = catalog(engine)
        assert "table:events" in before

        result = alembic("upgrade", "head", url=url)
        assert result.returncode == 0, result.stderr
        after = catalog(engine)
        assert "table:events" in after
        assert {"table:event_signups", "table:event_tickets", "table:event_checkins"} <= set(after)
        # The revision adds only its own objects: the pre-existing events table and its
        # index are untouched.
        assert set(before) <= set(after)

        result = alembic("downgrade", "base", url=url)
        assert result.returncode == 0, result.stderr
        assert catalog(engine) == before
        engine.dispose()
    finally:
        drop_database(name)


def test_event_id_becomes_a_foreign_key_once_the_events_table_exists():
    """订单要求的 event_id 外键：对方表在库里时，本次 upgrade 就把两条外键建上。

    The order asks for ``event_id`` to be a foreign key to ``events``, with a minimal stub
    while the workbench team's migration has not landed. This database already carries their
    table (the same shape ``scripts/events_stub.sql`` builds), so the revision adds both keys
    in the same upgrade — and the database, not the service layer, refuses a signup for an
    event that does not exist. The next test covers the other merge order.
    """
    name, url = temp_database("eventfk")
    try:
        engine = create_engine(url, future=True)
        stub = (ROOT / "scripts" / "events_stub.sql").read_text(encoding="utf-8")
        with engine.begin() as connection:
            connection.exec_driver_sql(stub)

        result = alembic("upgrade", "head", url=url)
        assert result.returncode == 0, result.stderr

        with engine.connect() as connection:
            keys = dict(
                connection.execute(
                    text(
                        "select conname, pg_get_constraintdef(oid) from pg_constraint "
                        "where conrelid in ('event_signups'::regclass, 'event_checkins'::regclass) "
                        "and contype = 'f'"
                    )
                ).fetchall()
            )
        assert keys["fk_event_signups_event_id"] == "FOREIGN KEY (event_id) REFERENCES events(id)"
        assert keys["fk_event_checkins_event_id"] == "FOREIGN KEY (event_id) REFERENCES events(id)"

        org, site, event, member = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    "insert into events (id, org_id, site_id, title, starts_at) "
                    "values (:event, :org, :site, '虚构活动', now())"
                ),
                {"event": event, "org": org, "site": site},
            )

        ids = {"org": org, "site": site, "event": event, "member": member, "company": None}
        with Session(engine) as session:
            session.add(signup(ids))
            session.commit()

        # An event id nobody created is refused by the key itself, not by the application.
        other = {"org": org, "site": site, "event": uuid.uuid4(), "member": uuid.uuid4(), "company": None}
        with pytest.raises(IntegrityError) as error:
            with Session(engine) as session:
                session.add(signup(other))
                session.commit()
        assert "fk_event_signups_event_id" in str(error.value)

        # Our downgrade must leave their table (and its row) exactly as it found them.
        result = alembic("downgrade", "base", url=url)
        assert result.returncode == 0, result.stderr
        with engine.connect() as connection:
            remaining = connection.execute(text("select count(*) from events")).scalar_one()
            keys = connection.execute(
                text(
                    "select count(*) from pg_constraint where confrelid = 'events'::regclass "
                    "and contype = 'f'"
                )
            ).scalar_one()
        assert remaining == 1
        assert keys == 0
        engine.dispose()
    finally:
        drop_database(name)


def test_event_id_stays_a_plain_uuid_until_the_events_table_lands():
    """The other merge order: without their table the revision still applies, no dangling key.

    A database that gets ``events`` later adds the two keys with the ``ALTER TABLE`` pair in
    the README; until then nothing references a table that is not there.
    """
    name, url = temp_database("noevent")
    try:
        engine = create_engine(url, future=True)
        result = alembic("upgrade", "head", url=url)
        assert result.returncode == 0, result.stderr
        with engine.connect() as connection:
            to_events = connection.execute(
                text(
                    "select count(*) from pg_constraint where confrelid = to_regclass('events') "
                    "and contype = 'f'"
                )
            ).scalar_one()
            all_keys = connection.execute(
                text(
                    "select conname from pg_constraint where contype = 'f' "
                    "and conrelid in ('event_signups'::regclass, 'event_checkins'::regclass)"
                )
            ).scalars().all()
        assert to_events == 0
        assert "fk_event_signups_event_id" not in all_keys
        assert "fk_event_checkins_event_id" not in all_keys

        # A signup still lands: nothing here depends on a table this delivery does not own.
        ids = {
            "org": uuid.uuid4(),
            "site": uuid.uuid4(),
            "event": uuid.uuid4(),
            "member": uuid.uuid4(),
            "company": None,
        }
        with Session(engine) as session:
            session.add(signup(ids))
            session.commit()
        engine.dispose()
    finally:
        drop_database(name)
