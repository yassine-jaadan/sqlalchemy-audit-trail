from datetime import date

from sqlalchemy_audit_trail import add_business_days, business_days_between, is_business_day


def test_weekend_is_not_a_business_day():
    assert not is_business_day(date(2026, 12, 19))  # Saturday
    assert is_business_day(date(2026, 12, 21))  # Monday


def test_holiday_is_skipped():
    holidays = [date(2026, 12, 21)]
    assert not is_business_day(date(2026, 12, 21), holidays)


def test_add_business_days_skips_weekend_and_holiday():
    # Friday 18 Dec 2026 + 2 business days, with Monday 21 a holiday -> Wednesday 23
    assert add_business_days(date(2026, 12, 18), 2, [date(2026, 12, 21)]) == date(2026, 12, 23)


def test_negative_count_goes_backwards():
    assert add_business_days(date(2026, 12, 21), -1) == date(2026, 12, 18)


def test_business_days_between_counts_end_not_start():
    assert business_days_between(date(2026, 12, 18), date(2026, 12, 23), [date(2026, 12, 21)]) == 2


def test_business_days_between_is_negative_when_reversed():
    assert business_days_between(date(2026, 12, 23), date(2026, 12, 18)) == -3


def test_same_day_is_zero():
    assert business_days_between(date(2026, 12, 21), date(2026, 12, 21)) == 0
