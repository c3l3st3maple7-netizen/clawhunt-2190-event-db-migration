"""AC1–AC4 plus the boundary cases around them (dialect-agnostic).

Every test here runs on SQLite in a clean checkout and on PostgreSQL 16 with
``TEST_DATABASE_URL`` set. The PostgreSQL-only proofs (real ``jsonb``, native
``uuid``, the partial index' predicate, ``alembic check``, merge order with the
``events`` table, the concurrent double-submit) live in ``test_postgres.py``.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError

from app.models import (
    ACTIVE_SIGNUP_PREDICATE,
    ACTIVE_SIGNUP_STATUSES,
    CHECKIN_METHODS,
    SIGNUP_STATUSES,
    CheckinMethod,
    EventCheckin,
    EventSignup,
    EventTicket,
    SignupStatus,
    TenantMixin,
    is_valid_ticket_no,
    new_ticket_no,
    validate_form_snapshot,
)
from conftest import SNAPSHOT

ROOT = Path(__file__).resolve().parents[1]


def make_signup(ids, status="confirmed", **kw) -> EventSignup:
    values = dict(
        event_id=ids["event"],
        member_id=ids["member"],
        status=status,
        form_snapshot=SNAPSHOT,
        org_id=ids["org"],
        site_id=ids["site"],
    )
    values.update(kw)
    return EventSignup(**values)


def make_checkin(ids, signup, **kw) -> EventCheckin:
    values = dict(
        event_id=ids["event"],
        signup_id=signup.id,
        method="qr",
        org_id=ids["org"],
        site_id=ids["site"],
    )
    values.update(kw)
    return EventCheckin(**values)


# ---------------------------------------------------------------- AC1
def test_ac1_migration_roundtrip(tmp_path):
    """upgrade head → downgrade base → upgrade head → alembic check, on a throwaway file.

    ``downgrade base`` (not only ``-1``) because the order's own merge test asks for
    the full way back: a revision that leaves an index, a type or a table behind
    poisons the next ``upgrade head``.
    """
    url = f"sqlite:///{tmp_path / 'ac1.db'}"
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    binary = [sys.executable, "-m", "alembic"]
    probe = subprocess.run([*binary, "--version"], capture_output=True, text=True)
    if probe.returncode != 0:
        found = shutil.which("alembic")
        if not found:
            pytest.skip("alembic is not installed for this interpreter")
        binary = [found]

    for args in (
        ("upgrade", "head"),
        # AC1 names `downgrade -1` explicitly; with a single revision it is the same as
        # `base`, but the literal command is what the acceptance text runs.
        ("downgrade", "-1"),
        ("upgrade", "head"),
        # ... and the full way back, so a leftover index or type cannot hide.
        ("downgrade", "base"),
        ("upgrade", "head"),
    ):
        result = subprocess.run([*binary, *args], cwd=ROOT, env=env, capture_output=True, text=True)
        assert result.returncode == 0, (args, result.stderr)

    check = subprocess.run([*binary, "check"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    assert "No new upgrade operations detected" in (check.stdout + check.stderr)

    inspector = inspect(create_engine(url))
    assert {"event_signups", "event_tickets", "event_checkins"} <= set(inspector.get_table_names())


def test_ac1_the_revision_never_creates_the_events_table(tmp_path):
    """The workbench team owns ``events``; a stub here would collide with their migration."""
    url = f"sqlite:///{tmp_path / 'ac1b.db'}"
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True)
    names = set(inspect(create_engine(url)).get_table_names())
    assert "events" not in names
    assert names >= {"event_signups", "event_tickets", "event_checkins"}


# ---------------------------------------------------------------- AC2
def test_ac2_second_confirmed_signup_rejected(session, ids):
    session.add(make_signup(ids))
    session.commit()

    session.add(make_signup(ids))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac2_pending_and_waitlisted_also_blocked(session, ids):
    session.add(make_signup(ids, status="waitlisted", waitlist_seq=1))
    session.commit()
    session.add(make_signup(ids, status="pending_review"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


@pytest.mark.parametrize("status", ["pending_review", "confirmed", "waitlisted"])
def test_ac2_every_active_status_blocks_the_next_one(session, ids, status):
    """The index predicate is exactly the three active states — check each of them."""
    session.add(make_signup(ids, status=status, waitlist_seq=2 if status == "waitlisted" else None))
    session.commit()
    session.add(make_signup(ids))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac2_resignup_after_cancel_allowed(session, ids):
    first = make_signup(ids)
    session.add(first)
    session.commit()
    first.status = "cancelled"
    first.cancelled_at = dt.datetime.now(dt.timezone.utc)
    first.cancel_reason = "行程冲突"
    session.commit()

    session.add(make_signup(ids))
    session.commit()
    assert session.query(EventSignup).count() == 2


def test_ac2_rejected_signup_does_not_block_new_one(session, ids):
    session.add(make_signup(ids, status="rejected"))
    session.commit()
    session.add(make_signup(ids))
    session.commit()
    assert session.query(EventSignup).count() == 2


def test_ac2_soft_deleted_row_does_not_block(session, ids):
    first = make_signup(ids)
    first.deleted_at = dt.datetime.now(dt.timezone.utc)
    session.add(first)
    session.commit()
    session.add(make_signup(ids))
    session.commit()
    assert session.query(EventSignup).count() == 2


def test_ac2_different_events_same_member_allowed(session, ids):
    session.add(make_signup(ids))
    session.commit()
    session.add(EventSignup(
        event_id=uuid.uuid4(),
        member_id=ids["member"],
        status="confirmed",
        form_snapshot=SNAPSHOT,
        org_id=ids["org"],
        site_id=ids["site"],
    ))
    session.commit()
    assert session.query(EventSignup).count() == 2


def test_ac2_different_members_same_event_allowed(session, ids):
    session.add(make_signup(ids))
    session.add(make_signup(ids, member_id=uuid.uuid4()))
    session.commit()
    assert session.query(EventSignup).count() == 2


# ---------------------------------------------------------------- AC3
def test_ac3_second_checkin_for_same_signup_fails(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()

    session.add(make_checkin(ids, signup))
    session.commit()

    session.add(make_checkin(ids, signup, method="manual"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac3_ticket_unique_per_signup_and_number(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()

    session.add(EventTicket(signup_id=signup.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"]))
    session.commit()

    session.add(EventTicket(signup_id=signup.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac3_two_tickets_may_not_share_a_number(session, ids):
    first_signup = make_signup(ids)
    second_signup = make_signup(ids, member_id=uuid.uuid4())
    session.add_all([first_signup, second_signup])
    session.commit()

    number = new_ticket_no()
    session.add(EventTicket(signup_id=first_signup.id, ticket_no=number, org_id=ids["org"], site_id=ids["site"]))
    session.commit()
    session.add(EventTicket(signup_id=second_signup.id, ticket_no=number, org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac3_a_manual_checkin_may_omit_the_ticket(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    session.add(make_checkin(ids, signup, method=CheckinMethod.manual, operator_id="staff-07", device_note="闸机离线"))
    session.commit()
    row = session.query(EventCheckin).one()
    assert row.ticket_id is None
    assert row.method is CheckinMethod.manual


# ---------------------------------------------------------------- AC4
UNIFIED = ("id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at")


@pytest.mark.parametrize("model", [EventSignup, EventTicket, EventCheckin])
def test_ac4_three_tables_have_seven_unified_fields(model):
    columns = [c.name for c in model.__table__.columns]
    for field in UNIFIED:
        assert field in columns, (model.__tablename__, field)
    assert len(UNIFIED) == 7


def test_ac4_unified_mixin_declares_seven_fields():
    assert TenantMixin.UNIFIED_FIELDS == UNIFIED


def test_ac4_form_snapshot_has_no_contact_keys():
    sample = dict(SNAPSHOT)
    assert validate_form_snapshot(sample) is sample
    for key in ("phone", "mobile", "email", "wechat", "qq", "id_card", "contact", "tel"):
        with pytest.raises(ValueError):
            validate_form_snapshot({**SNAPSHOT, key: "13800000000"})


def test_ac4_contact_keys_are_found_when_nested():
    """The answers object is where a phone number would realistically hide."""
    with pytest.raises(ValueError) as caught:
        validate_form_snapshot({**SNAPSHOT, "answers": {"q1": "是", "q2": {"email": "a@b.test"}}})
    assert "answers.q2.email" in str(caught.value)
    with pytest.raises(ValueError):
        validate_form_snapshot({**SNAPSHOT, "extra": [{"wechat": "wxid"}]})


def test_ac4_contact_key_check_is_case_insensitive():
    with pytest.raises(ValueError):
        validate_form_snapshot({**SNAPSHOT, "Phone": "13800000000"})


def test_ac4_contact_key_check_covers_chinese_and_camel_case_keys():
    """The platform is Chinese: a custom question key is as likely to be 手机号 as phone."""
    for key in ("手机", "手机号", "电话", "座机", "邮箱", "电子邮件", "微信", "微信号", "联系方式", "身份证号"):
        with pytest.raises(ValueError):
            validate_form_snapshot({**SNAPSHOT, key: "虚构"})
    for key in ("phoneNumber", "phone_number", "phone_no", "MobileNo", "mobile_number", "emailAddress", "email_address", "weChatId", "contact", "wx"):
        with pytest.raises(ValueError):
            validate_form_snapshot({**SNAPSHOT, key: "虚构"})
    # Not a contact field: the rule must not turn into a substring filter.
    validate_form_snapshot({**SNAPSHOT, "hotel": "星海酒店", "q1": "是", "company_size": "50"})


def test_ac4_the_model_itself_refuses_a_snapshot_with_contact_fields(ids):
    """Enforcement lives in the model, not only in an optional helper a caller may skip."""
    with pytest.raises(ValueError, match="contact fields"):
        make_signup(ids, form_snapshot={**SNAPSHOT, "answers": {"q2": {"手机号": "13800000000"}}})
    with pytest.raises(ValueError):
        make_signup(ids, form_snapshot=["not", "an", "object"])


def test_ac4_ticket_no_is_twelve_upper_alnum():
    for _ in range(200):
        value = new_ticket_no()
        assert is_valid_ticket_no(value)
        assert len(value) == 12
        assert value == value.upper()
        assert all(ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" for ch in value)
    assert not is_valid_ticket_no("abcdef123456")
    assert not is_valid_ticket_no("ABC123")
    assert not is_valid_ticket_no("ABC-23XYZ789")
    assert not is_valid_ticket_no("")


def test_ac4_invalid_ticket_length_rejected_by_db(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    session.add(EventTicket(signup_id=signup.id, ticket_no="SHORT1", org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac4_lowercase_ticket_no_rejected_by_db(session, ids):
    """Uppercase is part of the contract, not only of the generator."""
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    session.add(EventTicket(signup_id=signup.id, ticket_no="abc123xyz789", org_id=ids["org"], site_id=ids["site"]))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ac4_token_version_starts_at_one_and_cannot_go_below(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    ticket = EventTicket(signup_id=signup.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"])
    session.add(ticket)
    session.commit()
    session.refresh(ticket)
    assert ticket.token_version == 1

    ticket.token_version = 0
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


# ---------------------------------------------------------------- enums / domain rules
def test_the_python_enums_match_the_database_check_values():
    assert SIGNUP_STATUSES == ("pending_review", "confirmed", "waitlisted", "rejected", "cancelled")
    assert CHECKIN_METHODS == ("qr", "manual")
    assert ACTIVE_SIGNUP_STATUSES == ("pending_review", "confirmed", "waitlisted")
    assert "'rejected'" not in ACTIVE_SIGNUP_PREDICATE
    assert "'cancelled'" not in ACTIVE_SIGNUP_PREDICATE
    assert "deleted_at IS NULL" in ACTIVE_SIGNUP_PREDICATE


def test_unknown_status_is_refused_before_it_reaches_the_database(session, ids):
    with pytest.raises(ValueError, match="not a valid SignupStatus"):
        session.add(make_signup(ids, status="approved"))
        session.commit()
    session.rollback()


def test_unknown_checkin_method_is_refused(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    with pytest.raises(ValueError, match="not a valid CheckinMethod"):
        session.add(make_checkin(ids, signup, method="nfc"))
        session.commit()
    session.rollback()


def test_status_round_trips_as_an_enum(session, ids):
    session.add(make_signup(ids, status="waitlisted", waitlist_seq=3))
    session.commit()
    row = session.query(EventSignup).one()
    assert row.status is SignupStatus.waitlisted
    assert row.status == "waitlisted"  # str enum: comparisons with raw text keep working


def test_reissue_bumps_the_token_version_and_changes_the_number(session, ids):
    signup = make_signup(ids)
    session.add(signup)
    session.commit()
    ticket = EventTicket(signup_id=signup.id, ticket_no=new_ticket_no(), org_id=ids["org"], site_id=ids["site"])
    session.add(ticket)
    session.commit()

    old_number = ticket.ticket_no
    ticket.revoked_at = dt.datetime.now(dt.timezone.utc)
    session.commit()
    assert ticket.is_revoked

    new_number = ticket.reissue()
    session.commit()
    session.refresh(ticket)
    assert ticket.token_version == 2
    assert ticket.ticket_no == new_number != old_number
    assert ticket.revoked_at is None
    assert is_valid_ticket_no(ticket.ticket_no)
