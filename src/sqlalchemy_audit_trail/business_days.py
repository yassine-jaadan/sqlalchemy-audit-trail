"""Business days: weekends and public holidays excluded. Pure functions, no database."""

from collections.abc import Iterable
from datetime import date, timedelta


def is_business_day(day: date, holidays: Iterable[date] = ()) -> bool:
    return day.weekday() < 5 and day not in set(holidays)


def add_business_days(start: date, count: int, holidays: Iterable[date] = ()) -> date:
    """Date reached after ``count`` business days from ``start`` (start itself not counted)."""
    excluded = set(holidays)
    day, remaining = start, count
    step = 1 if count >= 0 else -1
    while remaining:
        day += timedelta(days=step)
        if is_business_day(day, excluded):
            remaining -= step
    return day


def business_days_between(start: date, end: date, holidays: Iterable[date] = ()) -> int:
    """Business days from ``start`` (excluded) to ``end`` (included); negative if end < start."""
    if end == start:
        return 0
    excluded = set(holidays)
    sign = 1 if end > start else -1
    low, high = (start, end) if sign == 1 else (end, start)
    total, day = 0, low
    while day < high:
        day += timedelta(days=1)
        if is_business_day(day, excluded):
            total += 1
    return sign * total
