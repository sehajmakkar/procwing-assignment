"""The follow-up sequence from playbook.json."""

import string
from datetime import timedelta
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

FIELDS = {"invoice_no", "contact_name", "amount_inr", "due_date"}


class PlaybookError(Exception):
    """playbook.json cannot be used. The message says why."""


class Step(BaseModel):
    model_config = ConfigDict(frozen=True)

    step: int
    name: str = Field(min_length=1)
    day: int = Field(ge=0)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)

    @model_validator(mode="after")
    def only_known_fields(self) -> Self:
        for text in (self.subject, self.body):
            used = {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}
            if unknown := used - FIELDS:
                raise ValueError(f"unknown field {', '.join(sorted(unknown)) or '{}'}")
        return self


class Playbook(BaseModel):
    model_config = ConfigDict(frozen=True)

    steps: tuple[Step, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def in_order(self) -> Self:
        if [step.step for step in self.steps] != list(range(1, len(self.steps) + 1)):
            raise ValueError("steps must be numbered 1, 2, 3 and so on")
        days = [step.day for step in self.steps]
        if days != sorted(set(days)):
            raise ValueError("each step must be on a later day than the one before")
        return self

    def wait_after(self, step: int) -> timedelta | None:
        """How long after this step the next one is due. None after the last step."""
        if step >= len(self.steps):
            return None
        return timedelta(days=self.steps[step].day - self.steps[step - 1].day)


def load_playbook(path: Path) -> Playbook:
    try:
        return Playbook.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        raise PlaybookError(f"Cannot use {path.name}: {error}") from None
