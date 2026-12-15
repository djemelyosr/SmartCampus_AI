"""SA-75 - interview slots: the default weekly grid, adjusted by the team.

A slot lasts SLOT_MINUTES. By default the bookable slots are Monday-Friday at SLOT_TIMES (Tunis time). The team registers
changes in `available_slots`: a row with is_open=True opens a slot (extra hour, Saturday...), is_open=False closes one.
Every reader (candidate slots, booking, team planning, invitations) goes through `open_slots` / `is_open`, so they agree.
"""

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import AvailableSlot

TUNIS = timezone(timedelta(hours=1))  # Tunisia: UTC+1, no DST
SLOT_TIMES = [time(9, 0), time(10, 0), time(11, 30), time(14, 0)]  # default grid, Monday to Friday
SLOT_MINUTES = 30
FIRST_START, LAST_START = time(8, 0), time(18, 0)  # a slot the team opens starts between 08:00 and 18:00, on :00 or :30


def as_utc(dt: datetime) -> datetime:
    """Incoming values: a naive datetime is read as Tunis time."""
    return (dt if dt.tzinfo else dt.replace(tzinfo=TUNIS)).astimezone(timezone.utc)


def db_utc(dt: datetime) -> datetime:
    """Values read from the DB: aware on PostgreSQL, naive (already UTC) on SQLite."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def in_grid(at_utc: datetime) -> bool:
    local = at_utc.astimezone(TUNIS)
    return local.weekday() < 5 and local.time().replace(tzinfo=None) in SLOT_TIMES and not local.second and not local.microsecond


def well_formed(at_utc: datetime) -> bool:
    """A slot the team may open: on the hour or half hour, starting between FIRST_START and LAST_START (Tunis time)."""
    local = at_utc.astimezone(TUNIS)
    t = local.time().replace(tzinfo=None)
    return local.minute in (0, 30) and not local.second and not local.microsecond and FIRST_START <= t <= LAST_START


def overrides(db: Session, lo_utc: datetime, hi_utc: datetime) -> dict[datetime, AvailableSlot]:
    rows = db.scalars(select(AvailableSlot).where(AvailableSlot.starts_at >= lo_utc, AvailableSlot.starts_at < hi_utc)).all()
    return {db_utc(r.starts_at): r for r in rows}


def is_open(db: Session, at_utc: datetime) -> bool:
    row = overrides(db, at_utc, at_utc + timedelta(seconds=1)).get(at_utc)
    return row.is_open if row else in_grid(at_utc)


def grid(first: date, days: int) -> set[datetime]:
    out = set()
    for d in range(days):
        day = first + timedelta(days=d)
        if day.weekday() < 5:
            out.update(datetime.combine(day, t, tzinfo=TUNIS).astimezone(timezone.utc) for t in SLOT_TIMES)
    return out


def period(first: date, days: int) -> tuple[datetime, datetime]:
    lo = datetime.combine(first, time(0), tzinfo=TUNIS).astimezone(timezone.utc)
    return lo, lo + timedelta(days=days)


def open_slots(db: Session, first: date, days: int) -> list[datetime]:
    """Open slots (UTC, sorted) of the `days` days starting on `first`: the grid minus closed slots plus opened ones."""
    ov = overrides(db, *period(first, days))
    return sorted({s for s in grid(first, days) if s not in ov} | {s for s, r in ov.items() if r.is_open})
