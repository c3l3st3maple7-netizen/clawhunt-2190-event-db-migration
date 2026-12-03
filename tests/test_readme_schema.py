"""README ↔ schema: the field / index / constraint tables must match the real DDL.

The order asks for a README that explains the fields, and a reviewer's most common
complaint after the last delivery was documentation that had drifted from the
migration. So the README tables are machine-checked:

* every column, its PostgreSQL type and its nullability as documented == the model
  metadata == ``information_schema`` on the server (when one is configured);
* every constraint and index name documented == the names in the model, and on
  PostgreSQL == the names in ``pg_constraint`` / ``pg_indexes``.

The parser reads the blocks between ``<!-- schema:table -->`` / ``<!-- constraints:table -->``
markers, so the README stays readable for a human while the test keeps it honest.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from app.models import Base
from conftest import ROOT, TEST_DATABASE_URL

README = (ROOT / "README.md").read_text(encoding="utf-8")
PG = postgresql.dialect()

TYPE_ALIASES = {
    "timestamp with time zone": "timestamptz",
    "timestamptz": "timestamptz",
    "character varying": "varchar",
    "varchar": "varchar",
}


def normalise_type(value: str) -> str:
    value = value.strip().lower()
    value = value.replace("`", "")
    if value.startswith("varchar(") or value.startswith("character varying("):
        return value.replace("character varying", "varchar").replace(" ", "")
    if value in TYPE_ALIASES:
        return TYPE_ALIASES[value]
    return value.replace(" ", "")


def read_block(kind: str, table: str) -> list[list[str]]:
    match = re.search(rf"<!-- {kind}:{table} -->(.*?)<!-- /{kind}:{table} -->", README, re.S)
    assert match, f"README has no {kind} block for {table}"
    rows: list[list[str]] = []
    for line in match.group(1).strip().splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if set("".join(cells)) <= set("- "):
            continue
        if cells[0].lower() in ("列", "名称"):
            continue
        rows.append(cells)
    assert rows, f"README {kind} block for {table} is empty"
    return rows


def readme_columns(table: str) -> dict[str, tuple[str, str]]:
    documented: dict[str, tuple[str, str]] = {}
    for cells in read_block("schema", table):
        name = cells[0].strip("`")
        documented[name] = (normalise_type(cells[1]), cells[2].strip().upper())
    return documented


def readme_constraints(table: str) -> set[str]:
    return {cells[0].strip("`") for cells in read_block("constraints", table)}


def model_columns(table) -> dict[str, tuple[str, str]]:
    columns: dict[str, tuple[str, str]] = {}
    for column in table.columns:
        columns[column.name] = (
            normalise_type(column.type.compile(dialect=PG)),
            "NOT NULL" if not column.nullable else "NULL",
        )
    return columns


def model_constraints(table) -> set[str]:
    names: set[str] = set()
    for constraint in table.constraints:
        names.add(constraint.name or f"{table.name}_pkey")
    names.update(index.name for index in table.indexes)
    # Added by the PostgreSQL branch of the revision (regex syntax SQLite cannot parse).
    if table.name == "event_tickets":
        names.add("ck_event_tickets_ticket_no_charset")
    return names


TABLES = ("event_signups", "event_tickets", "event_checkins")


@pytest.mark.parametrize("table_name", TABLES)
def test_readme_columns_match_the_models(table_name):
    table = Base.metadata.tables[table_name]
    assert readme_columns(table_name) == model_columns(table)


@pytest.mark.parametrize("table_name", TABLES)
def test_readme_constraints_match_the_models(table_name):
    table = Base.metadata.tables[table_name]
    assert readme_constraints(table_name) == model_constraints(table)


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="needs a PostgreSQL server to compare the catalogue")
@pytest.mark.parametrize("table_name", TABLES)
def test_readme_columns_match_the_database(postgres_engine, table_name):
    with postgres_engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                select column_name, data_type, character_maximum_length, is_nullable
                  from information_schema.columns
                 where table_schema = 'public' and table_name = :table
                """
            ),
            {"table": table_name},
        ).fetchall()
    live = {}
    for name, data_type, length, nullable in rows:
        rendered = normalise_type(data_type)
        if length:
            rendered = f"{rendered}({length})"
        live[name] = (rendered, "YES" if nullable == "YES" else "NO")
    documented = {name: (kind, "YES" if null == "NULL" else "NO") for name, (kind, null) in readme_columns(table_name).items()}
    assert documented == live


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="needs a PostgreSQL server to compare the catalogue")
@pytest.mark.parametrize("table_name", TABLES)
def test_readme_constraints_match_the_database(postgres_engine, table_name):
    with postgres_engine.connect() as connection:
        constraints = {
            row[0]
            for row in connection.execute(
                text(
                    "select conname from pg_constraint where conrelid = to_regclass(:table)"
                ),
                {"table": table_name},
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in connection.execute(
                text("select indexname from pg_indexes where schemaname = 'public' and tablename = :table"),
                {"table": table_name},
            ).fetchall()
        }
    live = constraints | indexes
    assert readme_constraints(table_name) == live
