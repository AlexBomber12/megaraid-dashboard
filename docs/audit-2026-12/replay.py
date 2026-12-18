"""Offline diagnostic replay. Run from repository root in an isolated dev environment."""

import asyncio
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from megaraid_dashboard.config import Settings
from megaraid_dashboard.db import get_engine, get_sessionmaker
from megaraid_dashboard.db.dao import get_latest_snapshot
from megaraid_dashboard.db.models import Event
from megaraid_dashboard.services.drive_health import assess_drive_health
from megaraid_dashboard.services.event_detector import EventDetector
from megaraid_dashboard.services.scheduler import CollectorService

FIXTURES = Path("tests/fixtures/storcli/redacted")
FILES = {
    "/c0": "c0_show_all",
    "/c0/vall": "vall_show_all",
    "/c0/eall/sall": "eall_sall_show_all",
    "/c0/cv": "cv_show_all",
    "/c0/bbu": "bbu_show_all",
    "/c0/fall": "c0_fall_show_all_absent",
}
SMART = "S.M.A.R.T alert flagged by drive"


async def replay(root: Path) -> None:
    url = f"sqlite:///{root / 'audit.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    settings = Settings(
        _env_file=None,
        database_url=url,
        storcli_path=sys.executable,
        alert_smtp_host="offline.invalid",
        alert_smtp_port=1,
        alert_smtp_user="stub",
        alert_smtp_password="stub",
        alert_from="a@invalid.test",
        alert_to="b@invalid.test",
        admin_username="stub",
        admin_password_hash="stub",
        metrics_interval_seconds=300,
        metrics_enabled=False,
        log_level="WARNING",
    )
    engine = get_engine(url, sqlite_busy_timeout_ms=100)
    factory = get_sessionmaker(engine)
    service = CollectorService(
        settings=settings,
        session_factory=factory,
        event_detector=EventDetector(
            temp_warning=55,
            temp_critical=60,
            temp_hysteresis=5,
            roc_temp_warning=95,
            roc_temp_critical=105,
            roc_temp_hysteresis=5,
        ),
    )
    spawn = asyncio.create_subprocess_exec
    payloads = {k: (FIXTURES / (v + ".json")).read_text(encoding="utf8") for k, v in FILES.items()}
    response = root / "reply"
    child = "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())"

    async def local(
        exe: str, target: str, verb: str, what: str, flag: str, **kw: Any
    ) -> asyncio.subprocess.Process:
        if (exe, verb, flag) != (sys.executable, "show", "J") or target not in FILES:
            raise AssertionError("Unexpected command")
        if what not in ("all", "cc", "patrolread"):
            raise AssertionError("Unexpected probe")
        response.write_text(payloads[target] if what == "all" else "{}", encoding="utf8")
        return await spawn(sys.executable, "-I", "-S", "-c", child, str(response), **kw)

    pd = "/c0/eall/sall"
    original = payloads[pd]
    controller = payloads["/c0"]
    first = "Drive /c0/e252/s0"
    second = "Drive /c0/e252/s1"
    expected_serial = json.loads(original)["Controllers"][0]["Response Data"][
        first + " - Detailed Information"
    ][first + " Device attributes"]["SN"]
    try:
        with patch.object(asyncio, "create_subprocess_exec", local):
            for case in (
                "normal",
                "yes",
                "yes",
                "unknown",
                "swap",
                "key",
                "count",
                "numeric",
                "empty",
                "broken",
                "root",
                "failure",
                "recover",
            ):
                ctrl = json.loads(controller)
                if case == "numeric":
                    ctrl["Controllers"][0]["Response Data"]["Physical Drives"] = 9
                payloads["/c0"] = json.dumps(ctrl)
                obj = json.loads(original)
                data = obj["Controllers"][0]["Response Data"]
                for key in list(data):
                    if isinstance(data[key], list):
                        data[key + " - Detailed Information"][key + " State"][
                            "Drive Temperature"
                        ] = "35C"
                state = data[first + " - Detailed Information"][first + " State"]
                if case in ("yes", "unknown"):
                    state[SMART] = case
                if case == "swap":
                    data[first], data[second] = data[second], data[first]
                if case == "failure":
                    obj["Controllers"][0]["Command Status"]["Status"] = "Failure"
                if case == "count":
                    del data[second]
                payloads[pd] = {"empty": "", "broken": '{"Controllers":', "root": "[]"}.get(
                    case, json.dumps(obj)
                )
                if case == "key":
                    payloads[pd] = payloads[pd].replace(first, "Drive /c0/e252/s99")
                try:
                    result = str(await service.run_once())
                except (KeyError, TypeError) as error:
                    result = type(error).__name__
                with factory() as db:
                    snapshot = get_latest_snapshot(db)
                    if snapshot is None:
                        raise RuntimeError("Missing baseline")
                    disk = next(d for d in snapshot.physical_drives if d.slot_id == 0)
                    events = list(db.scalars(select(Event).order_by(Event.id)))
                    print(
                        "CASE",
                        case,
                        result,
                        snapshot.id,
                        disk.serial_number == expected_serial,
                        disk.smart_alert,
                        assess_drive_health(disk).label,
                        len(events),
                        events[-1].category if events else "-",
                    )
    finally:
        engine.dispose()


if __name__ == "__main__":
    with (
        TemporaryDirectory() as directory,
        patch.dict(
            os.environ,
            {k: os.environ[k] for k in ("SystemRoot", "PATH") if k in os.environ},
            clear=True,
        ),
    ):
        asyncio.run(replay(Path(directory)))
