"""Audit trail tests on an in-memory SQLite database with fictitious data."""

from datetime import datetime

import pytest
from sqlalchemy import String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from sqlalchemy_audit_trail import MASK, AuditBase, AuditedMixin, AuditLogEntry, log_event, set_actor


class Base(DeclarativeBase):
    pass


class Client(AuditedMixin, Base):
    __tablename__ = "client"
    __masked_columns__ = ("api_secret",)

    name: Mapped[str] = mapped_column(String(80))
    api_secret: Mapped[str | None] = mapped_column(String(80))
    archived_at: Mapped[datetime | None] = mapped_column()


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    AuditBase.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        set_actor(s, user_id=7, ip="203.0.113.5")
        yield s


def journal(session: Session) -> list[AuditLogEntry]:
    return list(session.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id)))


def test_creation_is_journaled_with_actor(session):
    session.add(Client(name="Client A"))
    session.commit()
    (entry,) = journal(session)
    assert entry.action == "creation"
    assert entry.table_name == "client"
    assert entry.user_id == 7
    assert entry.ip == "203.0.113.5"
    assert entry.after["name"] == "Client A"


def test_modification_records_before_and_after(session):
    client = Client(name="Client A")
    session.add(client)
    session.commit()
    client.name = "Client B"
    session.commit()
    entry = journal(session)[-1]
    assert entry.action == "modification"
    assert entry.before == {"name": "Client A"}
    assert entry.after == {"name": "Client B"}


def test_unchanged_flush_writes_no_entry(session):
    client = Client(name="Client A")
    session.add(client)
    session.commit()
    before_count = len(journal(session))
    client.name = "Client A"  # same value: nothing changed
    session.commit()
    assert len(journal(session)) == before_count


def test_masked_column_is_never_written_in_clear(session):
    client = Client(name="Client A", api_secret="s3cret-value")
    session.add(client)
    session.commit()
    client.api_secret = "another-value"
    session.commit()
    entries = journal(session)
    assert entries[0].after["api_secret"] == MASK
    assert entries[-1].before["api_secret"] == MASK
    assert entries[-1].after["api_secret"] == MASK
    assert "s3cret-value" not in str(entries[0].after)


def test_archive_and_restore_have_their_own_actions(session):
    client = Client(name="Client A")
    session.add(client)
    session.commit()
    client.archived_at = datetime(2026, 1, 1)
    session.commit()
    client.archived_at = None
    session.commit()
    actions = [e.action for e in journal(session)]
    assert actions == ["creation", "archivage", "restauration"]


def test_physical_delete_is_journaled(session):
    client = Client(name="Client A")
    session.add(client)
    session.commit()
    session.delete(client)
    session.commit()
    assert journal(session)[-1].action == "suppression"


def test_explicit_event_is_journaled_with_details(session):
    log_event(session, "export", table="client", details={"rows": 12})
    session.commit()
    (entry,) = journal(session)
    assert entry.action == "export"
    assert entry.user_id == 7
    assert entry.after == {"rows": 12}


def test_technical_columns_do_not_create_entries(session):
    client = Client(name="Client A")
    session.add(client)
    session.commit()
    client.name = "Client B"
    session.commit()
    entry = journal(session)[-1]
    assert "modified_at" not in entry.after
    assert "modified_by_id" not in entry.after
