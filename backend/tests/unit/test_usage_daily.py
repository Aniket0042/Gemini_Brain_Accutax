"""The usage page's 30-day series and week: gaps are zero, the week starts on Monday, today is last."""
import datetime

from gemini_brain.api import usage_routes as u
from gemini_brain.usage import limits


class _Store:
    def __init__(self, rows):
        self.rows = rows

    def user_daily_series(self, user_id, since, timezone):
        return self.rows


def _periods(day):  # a Wednesday
    start = datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc)
    return limits.Periods(month_start=start.replace(day=1), next_month=start, day_start=start, next_day=start,
                          month_key="", day_key="", utc_day_start=start)


def test_daily_30_fills_gaps_and_ends_today():
    p = _periods(datetime.date(2026, 12, 16))
    rows = [{"day": "2026-12-16", "credits": 40.0, "events": 2}, {"day": "2026-12-10", "credits": 20.0, "events": 1}]
    daily = u._daily_30(_Store(rows), 1, p)
    assert len(daily) == 30
    assert daily[-1] == {"day": "2026-12-16", "credits": 40.0, "events": 2}
    assert daily[0]["day"] == "2026-11-17" and daily[0]["credits"] == 0.0


def test_week_starts_monday():
    p = _periods(datetime.date(2026, 12, 16))  # Wednesday 16 Dec 2026
    rows = [{"day": "2026-12-14", "credits": 10.0, "events": 1}, {"day": "2026-12-13", "credits": 99.0, "events": 9},
            {"day": "2026-12-16", "credits": 5.0, "events": 1}]
    week = u._week(u._daily_30(_Store(rows), 1, p), p)
    assert week["starts"] == "2026-12-14"
    assert week["credits"] == 15.0 and week["events"] == 2
    assert week["resets_at"].startswith("2026-12-21")
