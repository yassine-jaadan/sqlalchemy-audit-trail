"""Audit trail for SQLAlchemy 2: who created, changed, archived or exported what, and when.

Every flush of an audited model is journaled automatically, whatever code triggered it.
Columns listed in ``__masked_columns__`` are never written in clear.

Conventions (documented in the README):
- An audited model inherits ``AuditedMixin``.
- A column named ``archived_at`` marks soft deletion (action ``archivage`` / ``restauration``).
- Physical deletes are journaled as ``suppression``; soft deletion is the expected path.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, event, insert, inspect, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

MASK = "***"
TECHNICAL_COLUMNS = frozenset({"version", "modified_at", "modified_by_id"})

# Set by your web layer (e.g. an auth dependency) before the request's database work starts.
current_actor_id: ContextVar[int | None] = ContextVar("current_actor_id", default=None)
current_actor_ip: ContextVar[str | None] = ContextVar("current_actor_ip", default=None)


def _now() -> datetime:
    return datetime.now(UTC)


class AuditBase(DeclarativeBase):
    """Own metadata for the journal table, so it can be created or migrated on its own."""


class AuditLogEntry(AuditBase):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    ip: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    table_name: Mapped[str | None] = mapped_column(String(64), index=True)
    row_id: Mapped[int | None] = mapped_column(Integer, index=True)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)


class AuditedMixin:
    """Add to every model that must be audited. Provides the id and the actor columns."""

    __audit__ = True
    __masked_columns__: tuple[str, ...] = ()
    __ignored_columns__: tuple[str, ...] = ()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    modified_by_id: Mapped[int | None] = mapped_column(Integer)


def _value(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, Enum):
        return v.value
    try:
        json.dumps(v)
        return v
    except TypeError:
        return str(v)


def _is_audited(obj: Any) -> bool:
    return isinstance(obj, AuditedMixin) and getattr(obj, "__audit__", False)


def _columns(obj: Any) -> list[str]:
    return [c.key for c in inspect(obj).mapper.column_attrs]


def _snapshot(obj: Any) -> dict:
    masked = set(getattr(obj, "__masked_columns__", ()))
    return {
        k: (MASK if k in masked and getattr(obj, k) is not None else _value(getattr(obj, k)))
        for k in _columns(obj)
    }


def set_actor(session: Session, user_id: int | None, ip: str | None = None) -> None:
    """Record who is acting on this session. Call it from authentication code."""
    session.info["actor_id"], session.info["actor_ip"] = user_id, ip


def current_actor(session: Session) -> tuple[int | None, str | None]:
    """Who is acting: the value set on the session, else the context variables."""
    return (
        session.info.get("actor_id", current_actor_id.get()),
        session.info.get("actor_ip", current_actor_ip.get()),
    )


PENDING_CHANGES = "audit_pending_changes"


def _changes(session: Session, obj: Any) -> dict[str, tuple[Any, Any]]:
    """Real changes of a dirty object as {column: (before, after)}, read before the flush.

    After a commit SQLAlchemy expires the columns, and setting an expired column does not
    keep its old value in memory. The stored row still holds the old value until the flush,
    so it is read from the database here. A set to the same value is not a change.
    """
    state = inspect(obj)
    candidates = [k for k in _columns(obj) if state.attrs[k].history.has_changes()]
    if not candidates or state.identity is None:
        return {}
    mapper = state.mapper
    columns = [mapper.column_attrs[k].columns[0].label(k) for k in candidates]
    pk = mapper.primary_key[0]
    stored = session.connection().execute(
        select(*columns).where(pk == state.identity[0])
    ).mappings().one()
    changes: dict[str, tuple[Any, Any]] = {}
    for k in candidates:
        old, new = stored[k], getattr(obj, k)
        if old != new:
            changes[k] = (old, new)
    return changes


@event.listens_for(Session, "before_flush")
def _stamp_actor(session: Session, _ctx, _instances) -> None:
    who, _ = current_actor(session)
    for obj in session.new:
        if isinstance(obj, AuditedMixin):
            obj.created_by_id = obj.created_by_id or who
            obj.modified_by_id = who
    pending: dict[int, tuple[Any, dict]] = {}
    for obj in session.dirty:
        if not isinstance(obj, AuditedMixin):
            continue
        changes = _changes(session, obj)
        if changes:
            pending[id(obj)] = (obj, changes)
            obj.modified_at = _now()
            obj.modified_by_id = who
    session.info[PENDING_CHANGES] = pending


@event.listens_for(Session, "after_flush")
def _journal_writes(session: Session, _ctx) -> None:
    entries: list[dict] = []
    who, ip = current_actor(session)

    for obj in session.new:
        if _is_audited(obj):
            entries.append({"action": "creation", "table_name": obj.__tablename__, "row_id": obj.id,
                                "before": None, "after": _snapshot(obj)})

    pending = session.info.pop(PENDING_CHANGES, {})
    for obj in session.dirty:
        if not _is_audited(obj) or id(obj) not in pending:
            continue
        masked = set(getattr(obj, "__masked_columns__", ()))
        ignored = set(getattr(obj, "__ignored_columns__", ())) | TECHNICAL_COLUMNS
        before, after = {}, {}
        for k, (old, new) in pending[id(obj)][1].items():
            if k in ignored:
                continue
            before[k] = MASK if k in masked else _value(old)
            after[k] = MASK if k in masked else _value(new)
        if not after:
            continue
        action = "modification"
        if "archived_at" in after:
            action = "archivage" if after["archived_at"] else "restauration"
        entries.append({"action": action, "table_name": obj.__tablename__, "row_id": obj.id,
                            "before": before, "after": after})

    for obj in session.deleted:
        if _is_audited(obj):  # soft deletion is the expected path
            entries.append({"action": "suppression", "table_name": obj.__tablename__, "row_id": obj.id,
                                "before": _snapshot(obj), "after": None})

    if entries:
        rows = [dict(entry, occurred_at=_now(), user_id=who, ip=ip) for entry in entries]
        session.connection().execute(insert(AuditLogEntry.__table__), rows)


def log_event(session: Session, action: str, *, table: str | None = None, row_id: int | None = None,
              details: dict | None = None, user_id: int | None = None) -> None:
    """Explicit event that is not a row change: login, failed login, export, import, restore..."""
    who, ip = current_actor(session)
    session.add(AuditLogEntry(
        action=action, table_name=table, row_id=row_id, after=details,
        user_id=user_id if user_id is not None else who, ip=ip,
    ))
