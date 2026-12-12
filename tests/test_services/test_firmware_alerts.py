from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from megaraid_dashboard.db.dao import (
    get_state,
    insert_snapshot,
    record_event,
    set_maintenance_state,
)
from megaraid_dashboard.db.models import Event
from megaraid_dashboard.services.controller_log import ControllerLogReader
from megaraid_dashboard.services.firmware_alerts import record_firmware_events
from megaraid_dashboard.services.notifier import run_notifier_cycle
from megaraid_dashboard.services.telegram_notifier import run_telegram_cycle
from megaraid_dashboard.storcli import StorcliError, StorcliSnapshot
from megaraid_dashboard.storcli.event_log import ControllerEvent, parse_event_log
from tests.test_services.test_telegram_notifier import FakeSender, FakeSmtp, _settings


def row(
    seq: int, level: int = 2, device: str | None = "sas:abc", code: str = "0xf", locale: int = 2
) -> ControllerEvent:
    return ControllerEvent(
        sequence=hex(seq),
        description=f"failure {seq}",
        time="12 s",
        event_class=level,
        locale=locale,
        device_key=device,
        code=code,
    )


def test_cursor_reset_rollback_and_invalid_sample(session: Session) -> None:
    now = datetime.now(UTC)

    def ingest(rows: list[ControllerEvent], serial: str = "A") -> None:
        record_firmware_events(session, rows, serial=serial, now=now)

    ingest([row(10)])
    session.commit()
    ingest([row(11)])
    session.rollback()
    assert get_state(session, "controller_log_alert_seq") == "10"
    ingest([row(11, 1), row(12, 0), row(13, -1), row(14, -2)])
    assert get_state(session, "controller_log_alert_seq") == "14"
    ingest([row(0).model_copy(update={"sequence": "invalid"})])
    assert get_state(session, "controller_log_alert_seq") == "14"
    assert list(session.scalars(select(Event))) == []
    ingest([row(4)])
    ingest([row(99)], "B")
    ingest([], "B")
    ingest([], "B")
    assert [e.summary for e in session.scalars(select(Event))] == [
        "Controller event log sequence reset"
    ] * 3
    ingest([row(0).model_copy(update={"sequence": "0"})], "B")
    assert get_state(session, "controller_log_alert_seq") == "0"


def test_point_delivery_and_suppression(session: Session, sample_snapshot: StorcliSnapshot) -> None:
    now = datetime.now(UTC)
    settings = _settings(dashboard_public_url="https://raid.example/prefix/")
    smtp, telegram = FakeSmtp(), FakeSender()

    def ingest(*rows: ControllerEvent, minutes: int = 0) -> None:
        record_firmware_events(
            session,
            rows,
            serial=sample_snapshot.controller.serial_number,
            now=now + timedelta(minutes=minutes),
        )
        session.commit()

    def deliver(minutes: int) -> tuple[int, int]:
        when = now + timedelta(minutes=minutes)
        email = run_notifier_cycle(session, smtp, settings=settings, now=when)
        tg = run_telegram_cycle(
            session, settings=settings, now=when, transport_factory=lambda _: telegram
        )
        return email.sent, tg.sent

    ingest(row(100))
    assert deliver(1) == (0, 0)
    ingest(row(101), row(102, 3), row(103, 3))
    alert = session.scalars(select(Event)).one()
    assert "failure 103 (+2 more)" in alert.summary
    assert len(alert.after_json["records"]) == 3
    set_maintenance_state(
        session, active=True, expires_at=now + timedelta(hours=1), started_by="operator"
    )
    session.commit()
    assert deliver(2) == (0, 0)
    insert_snapshot(session, sample_snapshot.model_copy(update={"captured_at": now}))
    failure = record_event(
        session,
        severity="warning",
        outcome="problem",
        category="system",
        subject="Controller",
        summary="Collection failed: timeout",
    )
    failure.occurred_at = now + timedelta(minutes=1)
    session.commit()
    assert deliver(4) == (0, 0)
    replacement = sample_snapshot.controller.model_copy(update={"serial_number": "replacement"})
    insert_snapshot(
        session,
        sample_snapshot.model_copy(
            update={"controller": replacement, "captured_at": now + timedelta(minutes=5)}
        ),
    )
    session.commit()
    assert deliver(6) == (0, 0)
    insert_snapshot(
        session, sample_snapshot.model_copy(update={"captured_at": now + timedelta(minutes=7)})
    )
    session.commit()
    assert deliver(8) == (0, 1)
    assert (
        f"3. failure 103 (№0x67, S/N {sample_snapshot.controller.serial_number})"
        in telegram.sent[0]
    )
    assert "https://raid.example/prefix/events?source=controller" in telegram.sent[0]
    ingest(row(104, 3))
    assert deliver(9) == (0, 0)
    assert (
        len(
            list(
                session.scalars(select(Event).where(Event.category == "controller_firmware_alert"))
            )
        )
        == 2
    )
    assert deliver(1500) == (1, 0)
    assert deliver(3000) == (0, 0)
    ingest(row(105, 4), row(106, device="sas:def"), row(107, code="0xaa"), row(108, 3))
    assert deliver(3001) == (1, 1)
    assert "failure 107" in smtp.sent[-1].body_text and "failure 108" not in telegram.sent[-1]
    ingest(row(109, device=None), row(110, device=None), row(111, device=None, locale=32))
    assert deliver(3002) == (1, 1)
    ingest(row(112, device=None, locale=32), row(113, device=None))
    assert deliver(3003) == (1, 1)
    assert "1. failure 113" in telegram.sent[-1]
    ingest(row(114, 3), minutes=60)
    assert deliver(3004) == (1, 1)


def test_reader_cache_expires_and_replacement_invalidates() -> None:
    reader = ControllerLogReader()
    ticks = Mock(return_value=100)
    with (
        patch("megaraid_dashboard.services.controller_log.monotonic", ticks),
        patch(
            "megaraid_dashboard.services.controller_log.read_event_log",
            side_effect=[[row(1)], StorcliError("unavailable"), [row(3)]],
        ) as read,
    ):
        assert reader.read("storcli", use_sudo=True)[0].sequence == "0x1"
        assert reader.read("storcli", use_sudo=True, serial="A")[0].sequence == "0x1"
        ticks.return_value = 125
        for _ in range(2):
            with pytest.raises(StorcliError, match="unavailable"):
                reader.read("storcli", use_sudo=True)
        assert reader.read("storcli", use_sudo=True, serial="B")[0].sequence == "0x3"
        assert read.call_count == 3


@pytest.mark.parametrize(
    ("description", "data", "expected"),
    [
        ("Error on PD 10(e0x08/s5) Path 500304801831d4c5", "", "sas:500304801831d4c5"),
        ("Error on PD 10(e0x08/s5) Path 0000000000000000", "", ""),
        ("Error", "SAS Address: 0x500304801831d4c5", "sas:500304801831d4c5"),
        ("Error", "SAS Address: 0xdead", ""),
        ("Error", "SAS Address: 0000000000000000", ""),
    ],
)
def test_device_identity(description: str, data: str, expected: str) -> None:
    sample = (
        f"seqNum: 0x10\nTime: 10:00\nLocale: 0x02\n"
        f"Event Description: {description}\nEvent Data:\n{data}\nStatus = Success"
    )
    assert (parse_event_log(sample)[0].device_key or "") == expected


def test_mixed_sequences_preserve_gap_without_replaying_alerts(session: Session) -> None:
    now = datetime.now(UTC)

    def ingest(*numbers: int) -> None:
        record_firmware_events(session, [row(i, device=None) for i in numbers], serial="A", now=now)
        session.commit()

    ingest(10)
    record_firmware_events(
        session, [row(1).model_copy(update={"sequence": "-1"})], serial="A", now=now
    )
    ingest(-1, 8)
    ingest(12, -1, 10)
    ingest(12, -1, 10)
    assert get_state(session, "controller_log_alert_seq") == "10"
    assert len(list(session.scalars(select(Event)))) == 1
    ingest(12, 11, 10)
    ingest(12, 11, 10)
    assert get_state(session, "controller_log_alert_seq") == "12"
    assert [e.after_json["notify_sequences"] for e in session.scalars(select(Event))] == [
        ["0xc"],
        ["0xb"],
    ]
