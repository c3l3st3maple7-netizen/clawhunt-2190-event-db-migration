"""event_checkins — 签到 (order §③).

One person, one check-in: ``signup_id`` is unique, so a second scan of the same
pass fails in the database rather than creating a second attendance record.
``ticket_id`` may be null because a manual 补签 does not need a ticket;
``event_id`` is carried on the row for on-site statistics, a plain UUID column
that the revision gives a foreign key to ``events`` whenever that table exists
(the ``events`` table is the workbench team's — see README, 对接点).

Invariants kept by the service layer rather than by a composite foreign key
(see README, 对接点): ``event_id`` must equal the event of the referenced
signup, and a non-null ``ticket_id`` must be the ticket of that same signup. A
composite FK was deliberately not added so that the revision stays usable while
the signup/ticket flows are still being written by the other orders — the
database keeps uniqueness, the service keeps consistency.
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, validates

from .base import CHECKIN_METHODS, Base, CheckinMethod, TenantMixin, UUIDType, checkin_method_column

METHOD_CHECK_SQL = "method IN ({})".format(", ".join(f"'{value}'" for value in CHECKIN_METHODS))


class EventCheckin(Base, TenantMixin):
    __tablename__ = "event_checkins"
    __table_args__ = (
        UniqueConstraint("signup_id", name="uq_event_checkins_signup_id"),
        Index("ix_event_checkins_event_checked_in", "event_id", "checked_in_at"),
        CheckConstraint(METHOD_CHECK_SQL, name="ck_event_checkins_method"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(UUIDType)
    signup_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("event_signups.id", name="fk_event_checkins_signup_id")
    )
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("event_tickets.id", name="fk_event_checkins_ticket_id"), nullable=True
    )
    method: Mapped[object] = mapped_column(checkin_method_column())
    operator_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checked_in_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    device_note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    @validates("method")
    def _validate_method(self, key: str, value):
        """Reject an unknown method at assignment time, not at flush time."""
        return value if isinstance(value, CheckinMethod) else CheckinMethod(str(value))
