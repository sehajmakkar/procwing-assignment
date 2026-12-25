from pathlib import Path

import pytest

from app.db import MIGRATIONS, Database


def test_opening_twice_keeps_the_data(tmp_path: Path) -> None:
    path = tmp_path / "folder" / "test.db"
    with Database(path).transaction() as db:
        db.execute("INSERT INTO gmail_login VALUES (1, 'a@b.c', x'00', NULL)")

    with Database(path).transaction() as db:
        assert db.execute("SELECT count(*) FROM gmail_login").fetchone()[0] == 1
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_a_failure_undoes_everything(database: Database) -> None:
    with pytest.raises(RuntimeError), database.transaction() as db:
        db.execute("INSERT INTO gmail_login VALUES (1, 'a@b.c', x'00', NULL)")
        raise RuntimeError

    with database.transaction() as db:
        assert db.execute("SELECT count(*) FROM gmail_login").fetchone()[0] == 0
