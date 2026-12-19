# sqlalchemy-audit-trail

Automatic audit trail for SQLAlchemy 2 models: who created, changed, archived or exported what, and when.

Every flush of an audited model is journaled automatically, whatever code triggered it, so no screen or
service can forget to log a change. Secret columns are masked before they reach the journal.

## What it records

| Action | When |
|---|---|
| `creation` | a new audited row is inserted |
| `modification` | one or more columns change (before and after values) |
| `archivage` / `restauration` | the `archived_at` column is set / cleared (soft deletion) |
| `suppression` | a row is physically deleted (soft deletion is the expected path) |
| any name you choose | an explicit event through `log_event`: login, export, import… |

Only real changes are journaled: setting a column to its current value writes nothing. Technical columns
(`modified_at`, `modified_by_id`, `version`) are not journaled as changes.

## Usage

```python
from datetime import datetime
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy import String
from sqlalchemy_audit_trail import AuditBase, AuditedMixin, log_event, set_actor

class Base(DeclarativeBase):
    pass

class Client(AuditedMixin, Base):
    __tablename__ = "client"
    __masked_columns__ = ("api_secret",)   # written as *** in the journal

    name: Mapped[str] = mapped_column(String(80))
    api_secret: Mapped[str | None] = mapped_column(String(80))
    archived_at: Mapped[datetime | None] = mapped_column()

# Create the journal table with your other tables (or migrate it separately):
#   AuditBase.metadata.create_all(engine)

with Session(engine) as session:
    set_actor(session, user_id=7, ip="203.0.113.5")   # call this from your authentication code
    ...
    log_event(session, "export", table="client", details={"rows": 12})
    session.commit()
```

The journal is the `audit_log` table (`AuditLogEntry` model), with `occurred_at`, `user_id`, `ip`,
`action`, `table_name`, `row_id`, `before` and `after`.

## Design choices

- **Hooks on `Session`.** Flush hooks are registered once, globally, when the package is imported. Every
  session that flushes an audited model is covered, whatever route or background job it belongs to.
- **Before-values are read before the flush.** After a commit SQLAlchemy expires columns, and setting an
  expired column does not keep its old value in memory. The stored row still holds the old value until
  the flush, so the library reads it there. Without this, the journal would record `None` as the
  before-value.
- **Masked columns.** A masked column is never copied in clear: the journal stores `***`.
- **Own metadata for the journal.** `AuditBase` keeps the journal table separate, so it can be created or
  migrated on its own.
- **Actor context.** `set_actor` stores the user and IP on the session. The library also reads two
  context variables (`current_actor_id`, `current_actor_ip`) for code that runs in another thread.

## Business days (`business_days.py`)

Small pure helpers, independent of the audit trail: `is_business_day`, `add_business_days`,
`business_days_between`. Weekends and the holidays you pass in are excluded.

## Tests

```
pip install -e ".[dev]"
pytest -q
ruff check src tests
```

Tests use an in-memory SQLite database and fictitious data only.

## Limits

- Requires SQLAlchemy 2.0 or later and Python 3.11 or later.
- Only column changes are journaled. Changes made with bulk statements (`update()` / `delete()` executed
  directly) bypass the session hooks and are not journaled.
- The journal stores whatever you put in `details` for explicit events. Keep secrets out of it.

## Status

Version 0.1.0. Extracted from a working application, with its tests rewritten on fictitious data.
