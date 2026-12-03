"""event_tickets — 电子票 (order §②).

One ticket per signup (``signup_id`` unique), a 12-character upper-case
alphanumeric number (``ticket_no`` unique), and ``token_version`` which is
bumped when a ticket is voided and re-issued so that a QR code rendered from an
old snapshot stops verifying. ``revoked_at`` records the void itself.

The 12-character rule is enforced by the database, not only by the generator:
``ck_event_tickets_ticket_no_length`` and ``ck_event_tickets_ticket_no_case``
hold on every dialect, and the PostgreSQL revision adds
``ck_event_tickets_ticket_no_charset`` (``ticket_no ~ '^[A-Z0-9]{12}$'``) so the
deployment also rejects punctuation.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TenantMixin, UUIDType
from .validation import new_ticket_no


class EventTicket(Base, TenantMixin):
    __tablename__ = "event_tickets"
    __table_args__ = (
        UniqueConstraint("signup_id", name="uq_event_tickets_signup_id"),
        UniqueConstraint("ticket_no", name="uq_event_tickets_ticket_no"),
        CheckConstraint("length(ticket_no) = 12", name="ck_event_tickets_ticket_no_length"),
        # Portable upper-case rule (PostgreSQL and SQLite both have upper()).
        CheckConstraint("ticket_no = upper(ticket_no)", name="ck_event_tickets_ticket_no_case"),
        CheckConstraint("token_version >= 1", name="ck_event_tickets_token_version"),
    )

    signup_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("event_signups.id", name="fk_event_tickets_signup_id")
    )
    ticket_no: Mapped[str] = mapped_column(String(12), nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    issued_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # -- domain behaviour -------------------------------------------------
    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    def reissue(self, now: dt.datetime | None = None) -> str:
        """作废重签: new number, ``token_version + 1``, clear the void.

        The QR code that was printed or screenshotted before this call no longer
        matches ``token_version``, so the door scanner can refuse it.
        """
        self.ticket_no = new_ticket_no()
        self.token_version = int(self.token_version or 1) + 1
        self.revoked_at = None
        self.issued_at = now or dt.datetime.now(dt.timezone.utc)
        return self.ticket_no
