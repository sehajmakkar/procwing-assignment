"""The only place that reads the time.

The agent lives by its own clock. At normal speed it follows real time. It can also run fast, so a
week passes in minutes, or be paused. Everything uses it, so promises expire at the same speed.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone

from app.db import Database

INDIA = timezone(timedelta(hours=5, minutes=30), "IST")
FASTEST = 86_400
"""One day every second."""


def real_now() -> datetime:
    return datetime.now(UTC)


def to_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def from_text(text: str) -> datetime:
    return datetime.fromisoformat(text)


def india_date(moment: datetime) -> date:
    return moment.astimezone(INDIA).date()


@dataclass(frozen=True)
class _Setting:
    """At this real moment it was this agent time. From there, time passes at this speed."""

    real_anchor: datetime
    agent_anchor: datetime
    speed: float
    paused: bool


class Clock:
    """Kept in memory, because the time is needed in the middle of database work.

    The database holds a copy, so the clock survives a restart.
    """

    def __init__(
        self,
        database: Database,
        speed: float = 1,
        start_date: date | None = None,
        real: Callable[[], datetime] = real_now,
    ) -> None:
        """The start date is used only when the database is new. It begins at 9 am in India."""
        _check_speed(speed)
        self._database = database
        self._real = real
        with database.transaction() as db:
            saved = db.execute("SELECT * FROM clock").fetchone()
        now = real()
        if saved is None:
            begin = datetime.combine(start_date, time(9), INDIA) if start_date else now
            self._setting = _Setting(now, begin, speed, paused=False)
        else:
            self._setting = _Setting(
                from_text(saved["real_anchor"]),
                from_text(saved["agent_anchor"]),
                saved["speed"],
                bool(saved["paused"]),
            )
            # In fast mode, time stops while the program is off. Otherwise a one-hour break
            # at one day a minute would skip 60 days and break every promise.
            if saved["speed"] != 1 and not saved["paused"]:
                self._setting = replace(
                    self._setting, real_anchor=now, agent_anchor=from_text(saved["last_seen"])
                )
        self._change(speed=speed)

    @property
    def speed(self) -> float:
        return self._setting.speed

    @property
    def paused(self) -> bool:
        return self._setting.paused

    def now(self) -> datetime:
        setting = self._setting
        moment = setting.agent_anchor
        if not setting.paused:
            passed = max(self._real() - setting.real_anchor, timedelta())
            moment += passed * setting.speed
        return moment.astimezone(UTC)

    def at(self, moment: datetime) -> datetime:
        """The agent's time at a recent real moment, such as when an email arrived.

        If that was before the last change of speed or a restart, only a clock at normal speed can
        tell. A fast clock was stopped, so it gives the time it stopped at. It is never later than
        now, even if the sender's clock is ahead of ours.
        """
        setting = self._setting
        passed = moment - setting.real_anchor
        if passed < timedelta() and (setting.speed != 1 or setting.paused):
            passed = timedelta()
        if setting.paused:
            passed = timedelta()
        return min((setting.agent_anchor + passed * setting.speed).astimezone(UTC), self.now())

    def remember(self) -> None:
        """Saves the current time, so a restart in fast mode continues from here."""
        with self._database.transaction() as db:
            db.execute("UPDATE clock SET last_seen = ?", (to_text(self.now()),))

    def set_speed(self, speed: float) -> None:
        _check_speed(speed)
        self._change(speed=speed)

    def pause(self) -> None:
        self._change(paused=True)

    def resume(self) -> None:
        self._change(paused=False)

    def _change(self, speed: float | None = None, paused: bool | None = None) -> None:
        """Changes how time passes from now on, without making it jump."""
        self._setting = _Setting(
            real_anchor=self._real(),
            agent_anchor=self.now(),
            speed=self.speed if speed is None else speed,
            paused=self.paused if paused is None else paused,
        )
        moment = to_text(self._setting.agent_anchor)
        with self._database.transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO clock"
                " (id, real_anchor, agent_anchor, last_seen, speed, paused)"
                " VALUES (1, ?, ?, ?, ?, ?)",
                (
                    to_text(self._setting.real_anchor),
                    moment,
                    moment,
                    self._setting.speed,
                    int(self._setting.paused),
                ),
            )


def _check_speed(speed: float) -> None:
    if not 0 < speed <= FASTEST:
        raise ValueError(f"Speed must be above 0 and at most {FASTEST}. To stop time, pause it.")
