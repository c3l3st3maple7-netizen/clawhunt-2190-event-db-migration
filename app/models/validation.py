"""Signup snapshot and ticket-number helpers.

``validate_form_snapshot`` walks the whole snapshot, not just the top level: the
custom question answers are a nested object and a phone number must not hide one
level down either. Only keys are inspected — a *value* is the applicant's own
text and may legitimately contain digits (a room number, a company name such as
"3M").

``is_valid_ticket_no`` is the Python twin of the database CHECK, so a caller gets
a clear error before a round-trip.
"""

from __future__ import annotations

import secrets
import string

from .base import FORBIDDEN_SNAPSHOT_KEYS, _TICKET_NO_RE, is_forbidden_snapshot_key


def _contact_keys(value, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_path = f"{path}.{key}" if path else str(key)
            if is_forbidden_snapshot_key(key):
                hits.append(key_path)
            hits.extend(_contact_keys(child, key_path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            hits.extend(_contact_keys(child, f"{path}[{index}]"))
    return hits


def validate_form_snapshot(snapshot: dict) -> dict:
    """报名快照只允许姓名、企业、职位与自定义问题答案，任何层级都不得含联系方式键。"""
    if not isinstance(snapshot, dict):
        raise ValueError("form_snapshot must be an object")
    hits = _contact_keys(snapshot)
    if hits:
        raise ValueError(f"form_snapshot must not contain contact fields: {sorted(hits)}")
    return snapshot


_TICKET_ALPHABET = string.ascii_uppercase + string.digits


def new_ticket_no() -> str:
    """A fresh 12-character upper-case alphanumeric ticket number.

    ``secrets`` rather than a counter: the number is printed on a badge and
    appears in a QR code, so it must not be guessable from the previous one.
    """
    return "".join(secrets.choice(_TICKET_ALPHABET) for _ in range(12))


def is_valid_ticket_no(value: str) -> bool:
    return bool(_TICKET_NO_RE.match(value or ""))
