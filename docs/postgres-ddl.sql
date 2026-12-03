BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 31b663ebd386

CREATE TABLE event_signups (
    event_id UUID NOT NULL, 
    member_id UUID NOT NULL, 
    company_id UUID, 
    status VARCHAR(32) NOT NULL, 
    waitlist_seq INTEGER, 
    form_snapshot JSONB NOT NULL, 
    review_note TEXT, 
    reviewed_by VARCHAR(64), 
    reviewed_at TIMESTAMP WITH TIME ZONE, 
    cancelled_at TIMESTAMP WITH TIME ZONE, 
    cancel_reason TEXT, 
    promoted_at TIMESTAMP WITH TIME ZONE, 
    id UUID NOT NULL, 
    org_id UUID NOT NULL, 
    site_id UUID NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    created_by VARCHAR(64) DEFAULT 'system' NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    deleted_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT ck_event_signups_status CHECK (status IN ('pending_review','confirmed','waitlisted','rejected','cancelled'))
);

CREATE INDEX ix_event_signups_event_status_seq ON event_signups (event_id, status, waitlist_seq);

CREATE INDEX ix_event_signups_member_id ON event_signups (member_id);

CREATE INDEX ix_event_signups_org_id ON event_signups (org_id);

CREATE UNIQUE INDEX uq_event_signups_active ON event_signups (event_id, member_id) WHERE status IN ('pending_review','confirmed','waitlisted') AND deleted_at IS NULL;

CREATE TABLE event_tickets (
    signup_id UUID NOT NULL, 
    ticket_no VARCHAR(12) NOT NULL, 
    token_version INTEGER DEFAULT 1 NOT NULL, 
    issued_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    revoked_at TIMESTAMP WITH TIME ZONE, 
    id UUID NOT NULL, 
    org_id UUID NOT NULL, 
    site_id UUID NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    created_by VARCHAR(64) DEFAULT 'system' NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    deleted_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT ck_event_tickets_ticket_no_length CHECK (length(ticket_no) = 12), 
    CONSTRAINT ck_event_tickets_ticket_no_case CHECK (ticket_no = upper(ticket_no)), 
    CONSTRAINT ck_event_tickets_token_version CHECK (token_version >= 1), 
    CONSTRAINT fk_event_tickets_signup_id FOREIGN KEY(signup_id) REFERENCES event_signups (id), 
    CONSTRAINT uq_event_tickets_signup_id UNIQUE (signup_id), 
    CONSTRAINT uq_event_tickets_ticket_no UNIQUE (ticket_no)
);

CREATE INDEX ix_event_tickets_org_id ON event_tickets (org_id);

CREATE TABLE event_checkins (
    event_id UUID NOT NULL, 
    signup_id UUID NOT NULL, 
    ticket_id UUID, 
    method VARCHAR(16) NOT NULL, 
    operator_id VARCHAR(64), 
    checked_in_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    device_note VARCHAR(200), 
    id UUID NOT NULL, 
    org_id UUID NOT NULL, 
    site_id UUID NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    created_by VARCHAR(64) DEFAULT 'system' NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT (CURRENT_TIMESTAMP) NOT NULL, 
    deleted_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT ck_event_checkins_method CHECK (method IN ('qr','manual')), 
    CONSTRAINT fk_event_checkins_signup_id FOREIGN KEY(signup_id) REFERENCES event_signups (id), 
    CONSTRAINT fk_event_checkins_ticket_id FOREIGN KEY(ticket_id) REFERENCES event_tickets (id), 
    CONSTRAINT uq_event_checkins_signup_id UNIQUE (signup_id)
);

CREATE INDEX ix_event_checkins_event_checked_in ON event_checkins (event_id, checked_in_at);

CREATE INDEX ix_event_checkins_org_id ON event_checkins (org_id);

ALTER TABLE event_signups ALTER COLUMN id SET DEFAULT gen_random_uuid();

ALTER TABLE event_tickets ALTER COLUMN id SET DEFAULT gen_random_uuid();

ALTER TABLE event_checkins ALTER COLUMN id SET DEFAULT gen_random_uuid();

ALTER TABLE event_tickets ADD CONSTRAINT ck_event_tickets_ticket_no_charset CHECK (ticket_no ~ '^[A-Z0-9]{12}$');

DO $$
BEGIN
  IF to_regclass('events') IS NOT NULL THEN
    ALTER TABLE event_signups
      ADD CONSTRAINT fk_event_signups_event_id FOREIGN KEY (event_id) REFERENCES events (id);
    ALTER TABLE event_checkins
      ADD CONSTRAINT fk_event_checkins_event_id FOREIGN KEY (event_id) REFERENCES events (id);
  END IF;
END $$;

INSERT INTO alembic_version (version_num) VALUES ('31b663ebd386') RETURNING alembic_version.version_num;

COMMIT;

