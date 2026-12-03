"""event_signups — 报名 (order §①).

One row per registration attempt. The important rule lives in the database:
at most one *active* signup per (event_id, member_id); "active" means
``status IN ('pending_review','confirmed','waitlisted') AND deleted_at IS NULL``.
A rejected, cancelled or soft-deleted row therefore no longer blocks a new
registration — which is exactly what a resubmission flow needs — while two
concurrent taps on 报名 cannot both land.

``event_id`` references the workbench team's ``events`` table without owning it:
the column is a plain UUID and the revision adds the foreign key when their table
is already there, so it applies before or after theirs (see README, 对接点).
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from .base import (
    ACTIVE_SIGNUP_PREDICATE,
    JSONVariant,
    SIGNUP_STATUSES,
    Base,
    SignupStatus,
    TenantMixin,
    UUIDType,
    signup_status_column,
)
from .validation import validate_form_snapshot

# Built from SignupStatus, so the CHECK and the Python enum can never drift apart.
STATUS_CHECK_SQL = "status IN ({})".format(", ".join(f"'{value}'" for value in SIGNUP_STATUSES))


class EventSignup(Base, TenantMixin):
    __tablename__ = "event_signups"
    __table_args__ = (
        # The rule the order spells out: no second live signup for the same member and event.
        Index(
            "uq_event_signups_active",
            "event_id",
            "member_id",
            unique=True,
            postgresql_where=text(ACTIVE_SIGNUP_PREDICATE),
            sqlite_where=text(ACTIVE_SIGNUP_PREDICATE),
        ),
        # Seat reads: "who is confirmed / waitlisted for this event, in waitlist order".
        Index("ix_event_signups_event_status_seq", "event_id", "status", "waitlist_seq"),
        # Mini-program "我的报名": one member's signups across events.
        Index("ix_event_signups_member_id", "member_id"),
        CheckConstraint(STATUS_CHECK_SQL, name="ck_event_signups_status"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(UUIDType)
    member_id: Mapped[uuid.UUID] = mapped_column(UUIDType)
    company_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    status: Mapped[object] = mapped_column(signup_status_column())
    waitlist_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    form_snapshot: Mapped[dict] = mapped_column(JSONVariant, nullable=False)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    promoted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @validates("status")
    def _validate_status(self, key: str, value):
        """Reject an unknown status at assignment time, not at flush time."""
        return value if isinstance(value, SignupStatus) else SignupStatus(str(value))

    @validates("form_snapshot")
    def _validate_form_snapshot(self, key: str, value):
        """The "no contact details" rule is enforced by the model, not only by a helper.

        Walks the whole snapshot (the custom answers are nested), so a phone key cannot
        hide one level down; the database still enforces NOT NULL and JSONB.
        """
        return validate_form_snapshot(value)
