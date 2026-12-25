"""The only place that reads the time. The adjustable clock is added with the core rules."""

from datetime import UTC, datetime


def real_now() -> datetime:
    return datetime.now(UTC)
