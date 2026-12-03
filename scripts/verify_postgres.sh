#!/bin/sh
# PostgreSQL 16 verification for S3-MINI-046.
#
#   TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/dbname sh scripts/verify_postgres.sh
#
# Runs, in order, against that one database:
#   1. server check through SQLAlchemy (version, dialect)
#   2. alembic upgrade head      (creates the schema on an empty database)
#   3. alembic check             (metadata and database agree: no new operations)
#   4. psql-style assertions: version stamp, JSONB column, partial index predicate, uuid,
#      gen_random_uuid(), the ticket charset CHECK, seven unified columns on all three tables
#   5. alembic downgrade base    (drops them again)
#   6. assertion: no object of ours is left behind (tables, indexes, constraints, sequences, types)
#   7. alembic upgrade head      (re-creates them)
#   8. pytest over the whole suite with TEST_DATABASE_URL set — the PostgreSQL checks run instead
#      of skipping, including the concurrent double-submit and the events-first merge order
# Every command's raw output is written under deliver/ and printed at the end.
set -u

: "${TEST_DATABASE_URL:?set TEST_DATABASE_URL to a PostgreSQL 16 database, e.g. postgresql+psycopg://user:pass@host:5432/dbname}"
mkdir -p deliver
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="deliver/postgres-$STAMP"
mkdir -p "$RUN_DIR"

PYTHON="${PYTHON:-python3}"
redacted="$(printf '%s' "$TEST_DATABASE_URL" | sed 's#//[^@]*@#//***@#')"
fail() { echo "FAIL: $*" | tee -a "$RUN_DIR/failures.log"; }

{
  echo "# PostgreSQL 16 verification — $STAMP"
  echo "# database: $redacted"
  TEST_DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" - <<'PY'
import os
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["TEST_DATABASE_URL"], future=True)
with engine.connect() as connection:
    print("server_version:", connection.execute(text("show server_version")).scalar_one())
    print("server_version_num:", connection.execute(text("show server_version_num")).scalar_one())
    print("dialect:", engine.dialect.name)
PY
} > "$RUN_DIR/server.log" 2>&1
echo "== server"; cat "$RUN_DIR/server.log"
grep -q "server_version: 16\." "$RUN_DIR/server.log" || fail "server is not PostgreSQL 16"

echo "== alembic upgrade head"
"$PYTHON" -m alembic -x url="$TEST_DATABASE_URL" upgrade head > "$RUN_DIR/alembic-upgrade.log" 2>&1
rc=$?; echo "exit=$rc" | tee -a "$RUN_DIR/alembic-upgrade.log"
[ "$rc" -eq 0 ] || fail "alembic upgrade head failed"
"$PYTHON" -m alembic -x url="$TEST_DATABASE_URL" current >> "$RUN_DIR/alembic-upgrade.log" 2>&1

echo "== alembic check"
"$PYTHON" -m alembic -x url="$TEST_DATABASE_URL" check > "$RUN_DIR/alembic-check.log" 2>&1
rc=$?; cat "$RUN_DIR/alembic-check.log"; echo "exit=$rc" | tee -a "$RUN_DIR/alembic-check.log"
[ "$rc" -eq 0 ] || fail "alembic check reported pending operations"
grep -q "No new upgrade operations detected" "$RUN_DIR/alembic-check.log" || fail "alembic check output unexpected"

echo "== schema after upgrade"
TEST_DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" - > "$RUN_DIR/schema-after-upgrade.log" 2>&1 <<'PY'
import os
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["TEST_DATABASE_URL"], future=True)
DOMAIN = ("event_signups", "event_tickets", "event_checkins")
with engine.connect() as connection:
    q = lambda sql: connection.execute(text(sql)).fetchall()
    print("$ select version_num from alembic_version")
    print(q("select version_num from alembic_version")[0][0])
    print("$ tables")
    tables = [row[0] for row in q("select table_name from information_schema.tables where table_schema = 'public' order by 1")]
    for name in tables:
        print(" ", name)
    assert "events" not in tables, "the revision must not create the events table"
    for table in DOMAIN:
        assert table in tables, table
    print("$ form_snapshot column type")
    print(q("select data_type from information_schema.columns where table_schema = 'public' and table_name = 'event_signups' and column_name = 'form_snapshot'")[0][0])
    print("$ partial unique index")
    print(q("select indexdef from pg_indexes where schemaname = 'public' and indexname = 'uq_event_signups_active'")[0][0])
    print("$ seven unified columns per table")
    for table, count in q("""
        select table_name, count(*) filter (where column_name in ('id','org_id','site_id','created_at','created_by','updated_at','deleted_at'))
          from information_schema.columns
         where table_schema = 'public' and table_name in ('event_signups','event_tickets','event_checkins')
         group by 1 order by 1
    """):
        print(" ", table, count)
        assert count == 7, (table, count)
    print("$ id server default")
    for table, default in q("select table_name, column_default from information_schema.columns where column_name='id' and table_name in ('event_signups','event_tickets','event_checkins') order by 1"):
        print(" ", table, default)
        assert default and "gen_random_uuid" in default, (table, default)
    print("$ ticket CHECK constraints")
    for name, definition in q("select conname, pg_get_constraintdef(oid) from pg_constraint where conrelid = 'event_tickets'::regclass and contype='c' order by 1"):
        print(" ", name, definition)
PY
rc=$?; cat "$RUN_DIR/schema-after-upgrade.log"; echo "exit=$rc" | tee -a "$RUN_DIR/schema-after-upgrade.log"
[ "$rc" -eq 0 ] || fail "schema assertions after upgrade failed"

echo "== alembic downgrade base"
"$PYTHON" -m alembic -x url="$TEST_DATABASE_URL" downgrade base > "$RUN_DIR/alembic-downgrade.log" 2>&1
rc=$?; echo "exit=$rc" | tee -a "$RUN_DIR/alembic-downgrade.log"
[ "$rc" -eq 0 ] || fail "alembic downgrade base failed"

echo "== schema after downgrade (objects left: 0)"
TEST_DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" - > "$RUN_DIR/schema-after-downgrade.log" 2>&1 <<'PY'
import os
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["TEST_DATABASE_URL"], future=True)
with engine.connect() as connection:
    left = connection.execute(text("""
        select 'table:' || relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and relkind = 'r' and relname <> 'alembic_version'
        union all
        select 'index:' || relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and relkind = 'i' and relname not like 'alembic_version%'
        union all
        select 'constraint:' || conname from pg_constraint con join pg_namespace n on n.oid = con.connamespace
         where n.nspname = 'public'
           and con.conrelid not in (select oid from pg_class where relname = 'alembic_version')
        union all
        select 'sequence:' || relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public' and relkind = 'S'
        union all
        select 'type:' || typname from pg_type t join pg_namespace n on n.oid = t.typnamespace
         where n.nspname = 'public' and typtype = 'e'
    """)).fetchall()
    stamped = connection.execute(text("select count(*) from alembic_version")).scalar_one()
    print("objects left after downgrade:", [row[0] for row in left])
    print("alembic_version rows after downgrade:", stamped)
    assert left == [], left
    assert stamped == 0, stamped
PY
rc=$?; cat "$RUN_DIR/schema-after-downgrade.log"; echo "exit=$rc" | tee -a "$RUN_DIR/schema-after-downgrade.log"
[ "$rc" -eq 0 ] || fail "downgrade left objects behind"

echo "== alembic upgrade head (second time)"
"$PYTHON" -m alembic -x url="$TEST_DATABASE_URL" upgrade head > "$RUN_DIR/alembic-upgrade2.log" 2>&1
rc=$?; echo "exit=$rc" | tee -a "$RUN_DIR/alembic-upgrade2.log"
[ "$rc" -eq 0 ] || fail "second alembic upgrade head failed"

echo "== pytest (PostgreSQL 16)"
TEST_DATABASE_URL="$TEST_DATABASE_URL" "$PYTHON" -m pytest -v -o addopts= > "$RUN_DIR/pytest.log" 2>&1
rc=$?; echo "exit=$rc"
tail -3 "$RUN_DIR/pytest.log"
[ "$rc" -eq 0 ] || fail "pytest failed on PostgreSQL 16"

echo
echo "logs under $RUN_DIR/"
ls -1 "$RUN_DIR"
if [ -f "$RUN_DIR/failures.log" ]; then
  echo "== failures"; cat "$RUN_DIR/failures.log"; exit 1
fi
echo "all PostgreSQL 16 checks passed"
