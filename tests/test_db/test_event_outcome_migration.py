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


@pytest.mark.parametrize("startup", [True, False])
def test_revision_failure_rolls_back_ddl_and_allows_retry(tmp_path: Path, startup: bool) -> None:
    from contextlib import closing

    from sqlalchemy.exc import IntegrityError

    from megaraid_dashboard.app import _upgrade_database
    from megaraid_dashboard.db import get_engine

    path = tmp_path / "retry.db"
    url = f"sqlite:///{path}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0009_event_deliveries")

    def upgrade() -> None:
        if not startup:
            command.upgrade(config, "head")
            return
        engine = get_engine(url)
        try:
            with engine.begin() as conn:
                _upgrade_database(url, connection=conn)
        finally:
            engine.dispose()

    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            INSERT INTO events(id,occurred_at,severity,category,subject,summary)
            VALUES(42,'2026-01-01 01:02:03','critical','vd_state','VD 0','degraded');
            INSERT INTO event_deliveries(event_id,channel,status,attempts)
            VALUES(42,'telegram','retry',2);
            CREATE TRIGGER interrupt BEFORE UPDATE ON alembic_version
            BEGIN SELECT RAISE(ABORT,'interrupted'); END;
        """)
        with pytest.raises(RuntimeError if startup else IntegrityError) as fault:
            upgrade()
        assert "interrupted" in str(fault.value.__cause__ if startup else fault.value)
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0009_event_deliveries",
        )
        assert "outcome" not in [r[1] for r in db.execute("PRAGMA table_info(events)")]
        db.execute("DROP TRIGGER interrupt")
        db.commit()
        upgrade()
        upgrade()
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0010_event_outcome",
        )
        assert db.execute(
            "SELECT events.id, occurred_at, outcome, channel, status, attempts FROM events "
            "JOIN event_deliveries ON events.id=event_id"
        ).fetchall() == [(42, "2026-01-01 01:02:03", None, "telegram", "retry", 2)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE events SET outcome='invalid'")


def test_supplied_idle_connection_persists_upgrade(tmp_path: Path) -> None:
    from contextlib import closing

    from megaraid_dashboard.db import get_engine

    path = tmp_path / "idle.db"
    engine = get_engine(f"sqlite:///{path}")
    try:
        with engine.connect() as conn:
            config = Config("alembic.ini")
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
                "0010_event_outcome",
            )
    finally:
        engine.dispose()
