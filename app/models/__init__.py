"""#2190 event-signup domain models.

The three model files the order asks for:

* ``signup.py``  — ``event_signups`` (partial unique index: one live signup per member and event)
* ``ticket.py``  — ``event_tickets`` (one ticket per signup, 12-char number, ``token_version`` re-issue)
* ``checkin.py`` — ``event_checkins`` (one check-in per signup)

Shared conventions live in ``base.py`` (seven unified columns, GUID type, enums) and
``validation.py`` holds the snapshot and ticket-number helpers. ``events`` is *not*
defined here on purpose: the workbench team owns it and ``event_id`` is a plain UUID
(README, 对接点).
"""

from .base import (  # noqa: F401
    ACTIVE_SIGNUP_PREDICATE,
    ACTIVE_SIGNUP_STATUSES,
    CHECKIN_METHODS,
    FORBIDDEN_SNAPSHOT_KEYS,
    JSONVariant,
    SIGNUP_STATUSES,
    TICKET_NO_PATTERN,
    CheckinMethod,
    EnumValue,
    GUID,
    SignupStatus,
    UUIDType,
    Base,
    TenantMixin,
    is_forbidden_snapshot_key,
    normalise_snapshot_key,
)
from .checkin import EventCheckin  # noqa: F401
from .signup import EventSignup  # noqa: F401
from .ticket import EventTicket  # noqa: F401
from .validation import is_valid_ticket_no, new_ticket_no, validate_form_snapshot  # noqa: F401

__all__ = [
    "ACTIVE_SIGNUP_PREDICATE",
    "ACTIVE_SIGNUP_STATUSES",
    "CHECKIN_METHODS",
    "FORBIDDEN_SNAPSHOT_KEYS",
    "JSONVariant",
    "SIGNUP_STATUSES",
    "TICKET_NO_PATTERN",
    "CheckinMethod",
    "EnumValue",
    "SignupStatus",
    "GUID",
    "UUIDType",
    "Base",
    "TenantMixin",
    "EventSignup",
    "EventTicket",
    "EventCheckin",
    "is_valid_ticket_no",
    "new_ticket_no",
    "validate_form_snapshot",
    "is_forbidden_snapshot_key",
    "normalise_snapshot_key",
]
