from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from job_seeker.collection.runs import next_scheduled_run

ART = ZoneInfo("America/Argentina/Buenos_Aires")  # UTC-3
NINE = time(9, 0)


def _art(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ART)


def test_due_today_at_nine_when_nothing_ran_yet() -> None:
    assert next_scheduled_run(None, None, _art(18, 7), ART, NINE) == _art(18, 9)


def test_past_due_after_nine_when_nothing_ran_today_so_it_catches_up() -> None:
    due = next_scheduled_run(_art(17, 9), None, _art(18, 15), ART, NINE)
    assert due == _art(18, 9)
    assert _art(18, 15) >= due


def test_tomorrow_once_a_run_was_requested_after_nine_today() -> None:
    # Includes a manual run: one run per morning is enough.
    assert next_scheduled_run(_art(18, 10), None, _art(18, 15), ART, NINE) == _art(19, 9)


def test_a_manual_run_before_nine_does_not_skip_the_daily_run() -> None:
    assert next_scheduled_run(_art(18, 8), None, _art(18, 8, 30), ART, NINE) == _art(18, 9)


def test_uses_local_date_not_utc_date() -> None:
    # 01:00 UTC on the 19th is still the 18th (22:00) in Buenos Aires.
    now = datetime(2026, 12, 19, 1, 0, tzinfo=UTC)
    assert next_scheduled_run(_art(18, 9), None, now, ART, NINE) == _art(19, 9)


def test_changing_the_time_after_todays_scheduled_run_waits_until_tomorrow() -> None:
    ran = _art(18, 9)
    assert next_scheduled_run(ran, ran, _art(18, 15), ART, time(18, 0)) == _art(19, 18)
    assert next_scheduled_run(ran, ran, _art(19, 7), ART, time(18, 0)) == _art(19, 18)
