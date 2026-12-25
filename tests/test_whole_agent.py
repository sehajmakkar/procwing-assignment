"""All 41 sample replies through the whole agent, with the answers Gemini gave earlier."""

import shutil
from datetime import timedelta
from pathlib import Path

from app.config import Settings
from app.loop import SAVED_ANSWERS
from app.reader import SavedReader
from scripts.play_customers import answer
from tests.test_replies import SAMPLES, World, after_the_first_reminders  # noqa: F401

EXPECTED = {
    "promised": "101 107 109 110 111 114 117 131 132 138 140 143",
    "disputed": "106 113 116 123 135 139",
    "awaiting_confirmation": "103 104 112 119 121 124 128 130 133 134 141",
    "needs_review": "115 122 129 142",
    "chasing": "102 105 108 118 120 125 126 127 136 137",
}


def test_every_invoice_ends_where_it_should(
    local_settings: Settings,
    after_the_first_reminders: Path,  # noqa: F811
) -> None:
    shutil.copy(after_the_first_reminders, local_settings.database_path)
    world = World(local_settings, SavedReader(SAVED_ANSWERS))
    for sample in SAMPLES:
        assert answer(world.database, sample)
    for _ in range(45):
        world.moment += timedelta(seconds=1)
        world.agent.turn()

    found: dict[str, list[str]] = {}
    for row in world.rows("SELECT invoice_no, status FROM invoice ORDER BY invoice_no"):
        found.setdefault(row["status"], []).append(row["invoice_no"].removeprefix("INV-"))
    assert {status: " ".join(numbers) for status, numbers in found.items()} == EXPECTED
    assert {row["state"] for row in world.rows("SELECT state FROM incoming_email")} == {"done"}

    # Everything a person must decide is in front of them, with the customer's own words.
    handoffs = world.rows("SELECT * FROM handoff WHERE closed_at IS NULL")
    assert len(handoffs) == 6 + 11 + 4
    assert all(row["customer_words"] for row in handoffs)
    # Nobody's money was counted as received, and nothing was finished without a person.
    assert world.rows("SELECT * FROM payment WHERE state = 'confirmed'") == []
