"""Shared conventions: GUID type, enum columns, the seven unified columns.

The platform convention (统一技术约定) is that every business table carries
``id (UUID)``, ``org_id``, ``site_id``, ``created_at``, ``created_by``,
``updated_at`` and ``deleted_at`` (soft delete). Nothing here stores money or
contact details.

Design notes that a reviewer will look for:

* ``GUID`` is a native ``uuid`` on PostgreSQL and a 36-character string on
  SQLite, so the same model, revision and test run on the deployment database
  and on a laptop with nothing installed. Python always sees ``uuid.UUID``.
* status / method are Python enums *and* database CHECK constraints. The
  Python side rejects an unknown value before the statement is sent; the CHECK
  guards raw SQL and any other writer (batch import, DBA fix-up).
* ``form_snapshot`` is ``jsonb`` on PostgreSQL (``JSON`` locally), one column
  definition shared by the model, the revision and the tests.
"""

from __future__ import annotations

import enum
import re
import uuid

from sqlalchemy import JSON, DateTime, Enum, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

# JSONB in the deployment, plain JSON where the server has no JSONB (SQLite).
JSONVariant = JSON().with_variant(JSONB, "postgresql")


class GUID(TypeDecorator):
    """Native ``uuid`` on PostgreSQL, 36-character string elsewhere."""

    impl = String(36)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGUUID(as_uuid=True))
        return dialect.type_descriptor(String(36))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return value if dialect.name == "postgresql" else str(value)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


UUIDType = GUID()


class SignupStatus(str, enum.Enum):
    """The five states of one signup (order §①)."""

    pending_review = "pending_review"  # 待审核
    confirmed = "confirmed"  # 已报名
    waitlisted = "waitlisted"  # 候补中
    rejected = "rejected"  # 未通过
    cancelled = "cancelled"  # 已取消

    @classmethod
    def active(cls) -> tuple["SignupStatus", ...]:
        """States that still hold a seat, i.e. the ones the partial unique index blocks."""
        return (cls.pending_review, cls.confirmed, cls.waitlisted)


class CheckinMethod(str, enum.Enum):
    """How the person was checked in (order §③)."""

    qr = "qr"  # 扫码
    manual = "manual"  # 手动补签


# Backwards-friendly plain tuples (used by the revision, the tests and the reader).
ACTIVE_SIGNUP_STATUSES = tuple(status.value for status in SignupStatus.active())
SIGNUP_STATUSES = tuple(status.value for status in SignupStatus)
CHECKIN_METHODS = tuple(method.value for method in CheckinMethod)

# The partial index predicate, built from SignupStatus so the enum and the index
# cannot drift apart. Must stay a literal: PostgreSQL needs it inside CREATE INDEX.
ACTIVE_SIGNUP_PREDICATE = "status IN ({}) AND deleted_at IS NULL".format(
    ", ".join(f"'{status}'" for status in ACTIVE_SIGNUP_STATUSES)
)

TICKET_NO_PATTERN = r"^[A-Z0-9]{12}$"
_TICKET_NO_RE = re.compile(TICKET_NO_PATTERN)

# Keys that must never reach form_snapshot: the snapshot holds 姓名/企业/职位 and
# custom question answers, never contact details (order §①, acceptance 4).
#
# The platform speaks Chinese, so a custom question key is as likely to be "手机号"
# as "phone"; both spellings are refused. Keys are compared after normalisation
# (lower-cased, separators removed) so phoneNumber / phone_number / Phone all match
# without a substring rule that would also reject a legit "hotel".
FORBIDDEN_SNAPSHOT_KEYS = frozenset(
    {
        # English spellings (normalised: no "_", "-", "." or space)
        "phone", "phoneno", "phonenumber", "phonenum", "mobile", "mobileno", "mobilenumber", "mobilephone",
        "email", "emailaddress", "emailaddr", "mail", "mailaddress", "wechat", "wechatid",
        "weixin", "weixinid", "wx", "wxid", "qq", "qqnumber", "qqno", "contact", "contactnumber",
        "tel", "telno", "telephone", "telephoneno", "cellphone", "fax", "idcard", "identitycard",
        # Chinese spellings a custom question is likely to use
        "手机", "手机号", "手机号码", "电话", "联系电话", "座机", "传真",
        "邮箱", "电子邮件", "电子邮箱", "邮件", "微信", "微信号",
        "联系方式", "身份证", "身份证号",
    }
)


def normalise_snapshot_key(key: object) -> str:
    """``Phone_Number`` / ``phoneNumber`` / ``手机号`` → one comparable token."""
    return "".join(ch for ch in str(key).lower() if ch not in "_- .")


def is_forbidden_snapshot_key(key: object) -> bool:
    return normalise_snapshot_key(key) in FORBIDDEN_SNAPSHOT_KEYS


class EnumValue(TypeDecorator):
    """A ``VARCHAR(n)`` column that speaks a Python enum.

    Rendered as plain ``VARCHAR(n)`` in DDL, so the model, ``alembic check`` and the
    migration agree exactly, while an unknown value fails in Python before the
    statement reaches the server.
    """

    impl = String
    cache_ok = True

    def __init__(self, enum_cls: type[enum.Enum], length: int):
        self.enum_cls = enum_cls
        self.length = length
        super().__init__(length=length)

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(String(self.length))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return value.value
        try:
            return self.enum_cls(str(value)).value
        except ValueError as exc:  # unknown status / method
            allowed = ", ".join(member.value for member in self.enum_cls)
            raise ValueError(f"{value!r} is not a valid {self.enum_cls.__name__} ({allowed})") from exc

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value if isinstance(value, self.enum_cls) else self.enum_cls(str(value))


def signup_status_column():
    return EnumValue(SignupStatus, 32)


def checkin_method_column():
    return EnumValue(CheckinMethod, 16)


class Base(DeclarativeBase):
    pass


class TenantMixin:
    """The seven unified columns shared by every business table."""

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(UUIDType)
    created_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        String(64), server_default=text("'system'"), nullable=False
    )
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    UNIFIED_FIELDS = ("id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at")
