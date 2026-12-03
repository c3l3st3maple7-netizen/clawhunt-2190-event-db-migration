"""#2190 统一字段类型约定（跨工单一致性）

统一字段的数据类型是跨工单契约的一部分：同一约定字段在 8 个 DB 工单里必须同类型，
否则 S2 集成时一次 JOIN/UNION 就会踩到隐式转换。本测试把这一约定钉在模型层：

* ``created_at`` / ``updated_at`` / ``deleted_at``：``TIMESTAMP WITH TIME ZONE``
  （PostgreSQL 的 ``timestamptz``；naive 时间戳在多站点、跨时区写入时会丢偏移量）。
* ``created_by``：``varchar(64)``，默认 ``'system'``（既装得下 UUID 字符串，也装得下
  服务账号名；不用 uuid 类型是为了让 ``system`` 等系统主体也有位置）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import DateTime, String

from app.models import Base

TABLES = Base.metadata.sorted_tables
AUDIT_STAMPS = ("created_at", "updated_at", "deleted_at")


def test_audit_timestamps_are_timezone_aware():
    offenders = []
    for table in TABLES:
        for name in AUDIT_STAMPS:
            column = table.columns.get(name)
            if column is None:
                continue
            if not isinstance(column.type, DateTime) or column.type.timezone is not True:
                offenders.append(f"{table.name}.{name}={column.type!r}")
    assert not offenders, offenders


def test_created_by_is_a_bounded_varchar():
    offenders = []
    for table in TABLES:
        column = table.columns.get("created_by")
        if column is None:
            continue
        if not isinstance(column.type, String) or column.type.length != 64:
            offenders.append(f"{table.name}.created_by={column.type!r}")
    assert not offenders, offenders
