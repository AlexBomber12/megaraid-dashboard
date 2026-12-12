import shutil
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config


def test_additive_migration_on_populated_database_copy(tmp_path: Path) -> None:
    original = tmp_path / "source.db"
    copy = tmp_path / "copy.db"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{original}")
    command.upgrade(config, "0009_event_deliveries")
    with sqlite3.connect(original) as db:
        db.execute(
            "INSERT INTO events(occurred_at,severity,category,subject,summary) "
            "VALUES(CURRENT_TIMESTAMP,'info','operator_action','old','example')"
        )
    shutil.copyfile(original, copy)
    config.set_main_option("sqlalchemy.url", f"sqlite:///{copy}")
    command.upgrade(config, "0010_event_outcome")
    with sqlite3.connect(copy) as db:
        assert db.execute("SELECT outcome FROM events").fetchall() == [(None,)]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE events SET outcome='invalid'")
    with sqlite3.connect(copy) as db:
        db.execute("UPDATE events SET outcome='change', notified_at=CURRENT_TIMESTAMP")
        db.execute(
            "INSERT INTO event_deliveries(event_id,channel,status,attempts) "
            "SELECT id,'telegram','retry',2 FROM events"
        )
    command.downgrade(config, "0009_event_deliveries")
    with sqlite3.connect(copy) as db:
        assert db.execute("SELECT summary FROM events").fetchall() == [("example",)]
        assert "outcome" not in [row[1] for row in db.execute("PRAGMA table_info(events)")]
        assert db.execute("SELECT notified_at FROM events").fetchone()[0] is not None
        assert db.execute("SELECT channel,status,attempts FROM event_deliveries").fetchall() == [
            ("telegram", "retry", 2)
        ]
    command.upgrade(config, "head")
    with sqlite3.connect(copy) as db:
        assert db.execute("SELECT outcome FROM events").fetchall() == [(None,)]
        assert db.execute("SELECT COUNT(*) FROM event_deliveries").fetchone() == (1,)
