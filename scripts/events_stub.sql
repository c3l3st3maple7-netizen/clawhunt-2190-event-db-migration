-- Local and integration fixture for the workbench team's events table (活动管理侧).
--
-- This file is NOT part of the delivery's Alembic revision and must not be installed by
-- it: the revision creates only event_signups / event_tickets / event_checkins and refers to
-- the event by a plain uuid, so it applies before the workbench team's events migration as
-- well as after it. Use this stub only when you need a real events row locally (an integration
-- sandbox, a demo, a manual QA pass):
--
--   psql "$DATABASE_URL" -f scripts/events_stub.sql
--
-- When their migration lands, delete nothing here — the real table simply replaces this shape
-- and the optional foreign keys in README (对接点) can then be added.

CREATE TABLE IF NOT EXISTS events (
    id          uuid PRIMARY KEY,
    org_id      uuid NOT NULL,
    site_id     uuid NOT NULL,
    title       varchar(200) NOT NULL,
    starts_at   timestamptz NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  varchar(64) NOT NULL DEFAULT 'system',
    updated_at  timestamptz NOT NULL DEFAULT now(),
    deleted_at  timestamptz
);

CREATE INDEX IF NOT EXISTS ix_events_org_id_starts_at ON events (org_id, starts_at);
