"""How amounts and dates are written for people in India."""

from datetime import date


def indian_number(amount: int) -> str:
    """988360 becomes 9,88,360."""
    digits = str(amount)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*groups, tail])


def rupees(amount: int) -> str:
    return f"Rs {indian_number(amount)}"


def long_date(day: date) -> str:
    """For example 5 December 2026."""
    return f"{day.day} {day:%B %Y}"
