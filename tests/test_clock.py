from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.clock import Clock, india_date, to_text
from app.db import Database

NOON = datetime(2026, 12, 21, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
ONE_DAY_A_MINUTE = 1440


class RealTime:
    """Stands in for the computer's own clock."""

    def __init__(self) -> None:
        self.moment = NOON

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, by: timedelta) -> None:
        self.moment += by


@pytest.fixture
def real() -> RealTime:
    return RealTime()


def test_follows_real_time_by_default(database: Database, real: RealTime) -> None:
    clock = Clock(database, real=real)
    real.advance(5 * MINUTE)

    assert clock.now() == NOON + 5 * MINUTE


def test_a_week_passes_in_seven_minutes(database: Database, real: RealTime) -> None:
    clock = Clock(database, speed=ONE_DAY_A_MINUTE, real=real)
    real.advance(7 * MINUTE)

    assert clock.now() == NOON + 7 * DAY


def test_can_start_on_a_chosen_date_in_india(database: Database, real: RealTime) -> None:
    clock = Clock(database, start_date=date(2026, 12, 1), real=real)

    assert clock.now() == datetime(2026, 12, 1, 3, 30, tzinfo=UTC)  # 9 am in India


def test_pausing_and_changing_speed_never_make_time_jump(
    database: Database, real: RealTime
) -> None:
    clock = Clock(database, speed=ONE_DAY_A_MINUTE, real=real)
    real.advance(MINUTE)
    clock.pause()
    real.advance(10 * MINUTE)
    assert clock.now() == NOON + DAY

    clock.resume()
    assert clock.now() == NOON + DAY
    clock.set_speed(1)
    real.advance(MINUTE)
    assert clock.now() == NOON + DAY + MINUTE


def test_fast_time_stops_while_the_program_is_off(tmp_path: Path, real: RealTime) -> None:
    path = tmp_path / "test.db"
    clock = Clock(Database(path), speed=ONE_DAY_A_MINUTE, real=real)
    real.advance(2 * MINUTE)
    clock.remember()
    real.advance(60 * MINUTE)

    restarted = Clock(Database(path), speed=ONE_DAY_A_MINUTE, real=real)

    assert restarted.now() == NOON + 2 * DAY


def test_normal_time_keeps_going_while_the_program_is_off(tmp_path: Path, real: RealTime) -> None:
    path = tmp_path / "test.db"
    Clock(Database(path), start_date=date(2026, 12, 1), real=real)
    real.advance(2 * DAY)

    # The start date is ignored now, because the database already has a time.
    restarted = Clock(Database(path), start_date=date(2027, 5, 5), real=real)

    assert india_date(restarted.now()) == date(2026, 12, 3)


def test_a_pause_survives_a_restart(tmp_path: Path, real: RealTime) -> None:
    path = tmp_path / "test.db"
    Clock(Database(path), real=real).pause()
    real.advance(DAY)

    restarted = Clock(Database(path), real=real)

    assert restarted.paused
    assert restarted.now() == NOON


def test_the_computers_clock_moving_back_does_not_move_time_back(
    database: Database, real: RealTime
) -> None:
    clock = Clock(database, real=real)
    real.advance(-DAY)

    assert clock.now() == NOON


@pytest.mark.parametrize("speed", [0, -1, 100_000])
def test_impossible_speeds_are_refused(database: Database, speed: float) -> None:
    with pytest.raises(ValueError, match="Speed"):
        Clock(database, speed=speed)


def test_the_time_can_be_read_during_database_work(database: Database, real: RealTime) -> None:
    clock = Clock(database, real=real)

    with database.transaction():
        assert clock.now() == NOON


def test_the_day_changes_at_midnight_in_india() -> None:
    assert india_date(datetime(2026, 12, 30, 18, 29, tzinfo=UTC)) == date(2026, 12, 30)
    assert india_date(datetime(2026, 12, 30, 18, 30, tzinfo=UTC)) == date(2026, 12, 31)


def test_saved_times_sort_correctly() -> None:
    whole = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)

    assert to_text(whole) < to_text(whole + timedelta(milliseconds=1)) < to_text(whole + MINUTE)
