from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from structlog.testing import capture_logs

from megaraid_dashboard.config import Settings
from megaraid_dashboard.db import (
    Base,
    ControllerSnapshot,
    Event,
    get_sessionmaker,
    insert_snapshot,
)
from megaraid_dashboard.services import scheduler as scheduler_module
from megaraid_dashboard.services.event_detector import EventDetector
from megaraid_dashboard.services.scheduler import CollectorService
from megaraid_dashboard.storcli import StorcliNotAvailable, StorcliSnapshot
from megaraid_dashboard.web.metrics import COLLECTOR_LAST_RUN_TIMESTAMP


@pytest.fixture
def service_session_factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    Base.metadata.create_all(engine)
    try:
        yield get_sessionmaker(engine)
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def reset_collector_last_run_timestamp() -> Iterator[None]:
    COLLECTOR_LAST_RUN_TIMESTAMP.set(0.0)
    try:
        yield
    finally:
        COLLECTOR_LAST_RUN_TIMESTAMP.set(0.0)


def test_get_last_collector_run_at_returns_none_when_gauge_zero() -> None:
    COLLECTOR_LAST_RUN_TIMESTAMP.set(0.0)

    assert scheduler_module.get_last_collector_run_at() is None


def test_get_last_collector_run_at_returns_none_when_gauge_has_no_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        COLLECTOR_LAST_RUN_TIMESTAMP,
        "collect",
        lambda: [SimpleNamespace(samples=[])],
    )

    assert scheduler_module.get_last_collector_run_at() is None


def test_get_last_collector_run_at_returns_aware_datetime_from_gauge() -> None:
    expected = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    COLLECTOR_LAST_RUN_TIMESTAMP.set(expected.timestamp())

    assert scheduler_module.get_last_collector_run_at() == expected


async def test_get_last_collector_run_at_after_successful_cycle(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
) -> None:
    service = _service(service_session_factory)
    completed = datetime(2026, 4, 25, 12, 45, 13, 123456, tzinfo=UTC)
    monkeypatch.setattr(scheduler_module, "time", completed.timestamp)

    async def successful_run_once() -> bool:
        return True

    monkeypatch.setattr(service, "run_once", successful_run_once)

    await service._run_collector_cycle()

    last_run_at = scheduler_module.get_last_collector_run_at()
    assert last_run_at == completed


async def test_run_once_persists_snapshot_and_events(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    previous = sample_snapshot.model_copy(
        deep=True,
        update={
            "captured_at": datetime(2026, 4, 25, 12, 0, tzinfo=UTC),
            "controller": sample_snapshot.controller.model_copy(update={"alarm_state": "Off"}),
        },
    )
    current = sample_snapshot.model_copy(
        deep=True,
        update={
            "captured_at": datetime(2026, 4, 25, 12, 5, tzinfo=UTC),
            "controller": sample_snapshot.controller.model_copy(update={"alarm_state": "On"}),
        },
    )
    with service_session_factory() as session:
        insert_snapshot(session, previous)
        session.commit()

    async def fake_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return current, {"controller": {"stored": True}}

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        fake_collect,
    )
    service = _service(service_session_factory)

    await service.run_once()

    with service_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ControllerSnapshot)) == 2
        events = list(session.scalars(select(Event).order_by(Event.id)))

    assert [(event.severity, event.category, event.summary) for event in events] == [
        (
            "info",
            "controller_alarm_setting_changed",
            "Controller buzzer setting changed from Off to On",
        )
    ]


async def test_run_once_records_failure_and_recovery(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    async def failing_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        raise StorcliNotAvailable("missing storcli")

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        failing_collect,
    )
    service = _service(service_session_factory)

    await service.run_once()

    async def successful_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return sample_snapshot, {"controller": {"stored": True}}

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        successful_collect,
    )

    await service.run_once()

    with service_session_factory() as session:
        system_events = list(
            session.scalars(select(Event).where(Event.category == "system").order_by(Event.id))
        )

    assert len(system_events) == 2
    assert system_events[0].severity == "warning"
    assert system_events[0].summary.startswith("Collection failed: StorcliNotAvailable:")
    assert (system_events[1].severity, system_events[1].summary) == (
        "info",
        "Collection recovered",
    )


async def test_run_once_records_persistence_failure(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    async def successful_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return sample_snapshot, {"controller": {"stored": True}}

    def failing_insert_snapshot(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise RuntimeError("database write failed PRIVATE-RAW-PAYLOAD")

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        successful_collect,
    )
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.insert_snapshot",
        failing_insert_snapshot,
    )
    service = _service(service_session_factory)

    with capture_logs() as logs:
        assert not await service.run_once()
    assert "PRIVATE-RAW-PAYLOAD" not in repr(logs)
    assert any(
        log["event"] == "collection_failed"
        and log.get("error_type") == "RuntimeError"
        and not log.get("exc_info")
        for log in logs
    )

    with service_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ControllerSnapshot)) == 0
        events = list(session.scalars(select(Event).order_by(Event.id)))

    assert len(events) == 1
    assert events[0].severity == "warning"
    assert events[0].category == "system"
    assert "PRIVATE-RAW-PAYLOAD" not in events[0].summary
    assert events[0].summary.startswith("Collection failed: RuntimeError: database write failed")


async def _record_failures(service: CollectorService, count: int) -> None:
    for _ in range(count):
        await service._record_collection_failure(StorcliNotAvailable("storcli timed out"))


def _store_snapshot_at(
    session_factory: sessionmaker[Session],
    snapshot: StorcliSnapshot,
    captured_at: datetime,
) -> None:
    with session_factory() as session:
        insert_snapshot(session, snapshot.model_copy(update={"captured_at": captured_at}))
        session.commit()


def _system_events(session_factory: sessionmaker[Session]) -> list[tuple[str, str]]:
    with session_factory() as session:
        return [
            (event.severity, event.summary)
            for event in session.scalars(
                select(Event).where(Event.category == "system").order_by(Event.id)
            )
        ]


async def test_single_collection_failure_is_only_a_warning(
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    _store_snapshot_at(
        service_session_factory, sample_snapshot, datetime.now(UTC) - timedelta(hours=1)
    )
    service = _service(service_session_factory)

    await _record_failures(service, 2)

    assert [severity for severity, _summary in _system_events(service_session_factory)] == [
        "warning",
        "warning",
    ]


async def test_prolonged_collection_outage_reports_stale_monitoring_once(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    _store_snapshot_at(
        service_session_factory, sample_snapshot, datetime.now(UTC) - timedelta(minutes=20)
    )
    service = _service(service_session_factory)

    await _record_failures(service, 4)

    events = _system_events(service_session_factory)
    assert [severity for severity, _summary in events] == [
        "warning",
        "warning",
        "warning",
        "critical",
        "warning",
    ]
    stale_summary = events[3][1]
    assert stale_summary.startswith("Monitoring stale: no successful collection for 2")
    assert stale_summary.endswith("min (3 failed polls); RAID state is unknown")
    from megaraid_dashboard.services.telegram_notifier import (
        is_telegram_alert,
        run_telegram_cycle_async,
    )
    from tests.test_services.test_telegram_notifier import FakeSender

    sender = FakeSender()
    with service_session_factory() as session:
        system_events = list(session.scalars(select(Event).where(Event.category == "system")))
        assert [is_telegram_alert(event) for event in system_events] == [
            False,
            False,
            False,
            True,
            False,
        ]
        result = await run_telegram_cycle_async(
            session,
            settings=service.settings,
            now=datetime.now(UTC),
            transport_factory=lambda _: sender,
        )
        assert result.sent == 1
        assert "мониторинг недоступен, состояние RAID неизвестно." in sender.sent[0]

    async def successful_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return sample_snapshot.model_copy(update={"captured_at": datetime.now(UTC)}), {}

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        successful_collect,
    )
    assert await service.run_once() is True

    assert _system_events(service_session_factory)[-1] == ("info", "Collection recovered")


async def test_recent_successful_collection_is_not_stale(
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    _store_snapshot_at(
        service_session_factory, sample_snapshot, datetime.now(UTC) - timedelta(minutes=5)
    )
    service = _service(service_session_factory)

    await _record_failures(service, 3)

    assert all(severity == "warning" for severity, _ in _system_events(service_session_factory))


async def test_failures_before_last_success_do_not_count_towards_staleness(
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    service = _service(service_session_factory)
    await _record_failures(service, 3)
    _store_snapshot_at(service_session_factory, sample_snapshot, datetime.now(UTC))

    await _record_failures(service, 2)

    assert all(severity == "warning" for severity, _ in _system_events(service_session_factory))


async def test_outage_without_any_snapshot_uses_first_failure_as_reference(
    service_session_factory: sessionmaker[Session],
) -> None:
    with service_session_factory() as session:
        for minutes_ago in (30, 25):
            session.add(
                Event(
                    occurred_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
                    severity="warning",
                    category="system",
                    subject="Controller",
                    summary="Collection failed: StorcliNotAvailable: storcli timed out",
                )
            )
        session.commit()
    service = _service(service_session_factory)

    await _record_failures(service, 1)

    events = _system_events(service_session_factory)
    assert events[-1][0] == "critical"
    assert events[-1][1].startswith("Monitoring stale: no successful collection for 30 min")


async def test_run_retention_once_invokes_retention_functions_in_order(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
) -> None:
    calls: list[str] = []
    call_thread_ids: list[int] = []
    event_loop_thread_id = threading.get_ident()

    def spy(name: str, return_value: int) -> Callable[..., int]:
        def _inner(*args: Any, **kwargs: Any) -> int:
            del args, kwargs
            calls.append(name)
            call_thread_ids.append(threading.get_ident())
            return return_value

        return _inner

    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.downsample_to_hourly",
        spy("downsample_to_hourly", 1),
    )
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.downsample_to_daily",
        spy("downsample_to_daily", 2),
    )
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.prune_raw_snapshots",
        spy("prune_raw_snapshots", 3),
    )
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.prune_hourly_metrics",
        spy("prune_hourly_metrics", 4),
    )
    service = _service(service_session_factory)

    await service.run_retention_once()

    assert calls == [
        "downsample_to_hourly",
        "downsample_to_daily",
        "prune_raw_snapshots",
        "prune_hourly_metrics",
    ]
    assert call_thread_ids
    assert all(thread_id != event_loop_thread_id for thread_id in call_thread_ids)


async def test_run_once_waits_for_retention_write_lock(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    service = _service(service_session_factory)
    retention_started = threading.Event()
    release_retention = threading.Event()

    def slow_retention_transaction() -> tuple[int, int, int, int]:
        retention_started.set()
        assert release_retention.wait(timeout=5)
        return (0, 0, 0, 0)

    async def fake_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return sample_snapshot, {"controller": {"stored": True}}

    monkeypatch.setattr(service, "_run_retention_transaction", slow_retention_transaction)
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        fake_collect,
    )

    retention_task = asyncio.create_task(service.run_retention_once())
    assert await asyncio.to_thread(retention_started.wait, 5)
    run_once_task = asyncio.create_task(service.run_once())

    try:
        await asyncio.sleep(0.05)
        with service_session_factory() as session:
            assert session.scalar(select(func.count()).select_from(ControllerSnapshot)) == 0
        assert run_once_task.done() is False
    finally:
        release_retention.set()

    await retention_task
    await run_once_task

    with service_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ControllerSnapshot)) == 1


async def test_run_once_completes_while_smtp_waits(
    monkeypatch: pytest.MonkeyPatch,
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
) -> None:
    service = _service(service_session_factory)
    notifier_started = threading.Event()
    release_notifier = threading.Event()

    with service_session_factory() as session:
        session.add(
            Event(
                occurred_at=service.clock(),
                category="system",
                severity="critical",
                subject="Controller",
                summary="Timeout",
                outcome="problem",
            )
        )
        session.commit()

    def slow_send(*args: Any, **kwargs: Any) -> None:
        notifier_started.set()
        assert release_notifier.wait(timeout=5)

    async def fake_collect(*, settings: Settings) -> tuple[StorcliSnapshot, dict[str, Any]]:
        del settings
        return sample_snapshot, {"controller": {"stored": True}}

    monkeypatch.setattr(
        scheduler_module.SmtpAlertTransport,
        "send",
        slow_send,
    )
    monkeypatch.setattr(
        "megaraid_dashboard.services.scheduler.collect_storcli_snapshot",
        fake_collect,
    )

    monkeypatch.setattr(scheduler_module, "_try_acquire_notifier_lock", lambda _: 7)
    monkeypatch.setattr(scheduler_module, "_release_notifier_lock", lambda _: None)
    notifier_task = asyncio.create_task(service._run_notifier_once())
    assert await asyncio.to_thread(notifier_started.wait, 5)
    run_once_task = asyncio.create_task(service.run_once())

    try:
        assert await asyncio.wait_for(run_once_task, timeout=3)
        assert not notifier_task.done()
    finally:
        release_notifier.set()

    await notifier_task
    with service_session_factory() as session:
        assert (
            session.scalar(select(Event.notified_at).where(Event.summary == "Timeout")) is not None
        )
        assert session.scalar(select(func.count()).select_from(ControllerSnapshot)) == 1


async def test_start_registers_jobs_and_shutdown_stops_scheduler(
    service_session_factory: sessionmaker[Session],
) -> None:
    service = _service(service_session_factory)

    scheduler = await service.start()
    try:
        assert {job.id for job in scheduler.get_jobs()} == {
            "metrics_collector",
            "metrics_retention",
            "event_notifier",
            "disk_space_monitor",
        }
        disk_space_job = scheduler.get_job("disk_space_monitor")
        assert disk_space_job is not None
        assert str(disk_space_job.trigger) == "interval[1:00:00]"
    finally:
        await service.shutdown(scheduler)

    assert scheduler.running is False


async def test_shutdown_waits_for_running_jobs(
    service_session_factory: sessionmaker[Session],
) -> None:
    service = _service(service_session_factory)
    scheduler = await service.start()
    started = asyncio.Event()
    release = asyncio.Event()
    finished = False

    async def slow_job() -> None:
        nonlocal finished
        started.set()
        await release.wait()
        finished = True

    tracked_job = asyncio.create_task(service._run_tracked_job(slow_job))
    await started.wait()

    shutdown = asyncio.create_task(service.shutdown(scheduler))
    await asyncio.sleep(0)

    assert shutdown.done() is False
    assert finished is False

    release.set()
    await shutdown
    await tracked_job

    assert finished is True
    assert scheduler.running is False


def _service(session_factory: sessionmaker[Session]) -> CollectorService:
    settings = _settings()
    return CollectorService(
        settings=settings,
        session_factory=session_factory,
        event_detector=EventDetector(
            temp_warning=100,
            temp_critical=110,
            temp_hysteresis=5,
            roc_temp_warning=settings.roc_temp_warning_celsius,
            roc_temp_critical=settings.roc_temp_critical_celsius,
            roc_temp_hysteresis=settings.roc_temp_hysteresis_celsius,
            cv_capacitance_warning_percent=settings.cv_capacitance_warning_percent,
        ),
        clock=lambda: datetime(2026, 4, 26, 12, 0, tzinfo=UTC),
    )


def _settings() -> Settings:
    return Settings(
        alert_smtp_host="smtp.example.test",
        alert_smtp_port=587,
        alert_smtp_user="alert@example.test",
        alert_smtp_password="test-token",
        alert_from="alert@example.test",
        alert_to="ops@example.test",
        admin_username="admin",
        admin_password_hash="test-bcrypt-hash",
        storcli_path="/usr/local/sbin/storcli64",
        metrics_interval_seconds=300,
        metrics_raw_retention_days=30,
        metrics_hourly_retention_days=365,
        database_url="sqlite:///:memory:",
        log_level="INFO",
    )


async def test_detector_commit_retry_and_unrelated_system_event(
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from megaraid_dashboard.db.dao import record_event
    from megaraid_dashboard.storcli import ForeignConfig

    service = _service(service_session_factory)
    collect = AsyncMock()
    monkeypatch.setattr(scheduler_module, "collect_storcli_snapshot", collect)
    for present in (True, False):
        snapshot = sample_snapshot.model_copy(
            update={
                "foreign_config": ForeignConfig(present=present),
                "captured_at": datetime.now(UTC),
            }
        )
        collect.return_value = (snapshot, {})
        with monkeypatch.context() as patch:

            def fail(*args: Any, **kwargs: Any) -> None:
                raise RuntimeError("simulated failure after detection")

            patch.setattr(scheduler_module, "record_event", fail)
            assert not await service.run_once()
        await _record_failures(service, 1)
        with service_session_factory() as session:
            record_event(
                session,
                category="system",
                severity="info",
                outcome="change",
                subject="Controller",
                summary="rebuild progress observed drive 252:3",
            )
            session.commit()
        assert await service.run_once()
        assert await service.run_once()
    with service_session_factory() as session:
        assert list(
            session.scalars(
                select(Event.outcome)
                .where(Event.category == "foreign_config_detected")
                .order_by(Event.id)
            )
        ) == ["problem", "resolved"]
        assert (
            len(list(session.scalars(select(Event).where(Event.summary == "Collection recovered"))))
            == 2
        )


async def test_roc_hysteresis_survives_restart_and_missing_sample(
    service_session_factory: sessionmaker[Session],
    sample_snapshot: StorcliSnapshot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    collect = AsyncMock()
    monkeypatch.setattr(scheduler_module, "collect_storcli_snapshot", collect)
    for temp in (None, 94, 98, 93, None, 96, 106, 103, 100, 93, 90):
        collect.return_value = (
            sample_snapshot.model_copy(
                update={
                    "controller": sample_snapshot.controller.model_copy(
                        update={"roc_temperature_celsius": temp}
                    ),
                    "captured_at": datetime.now(UTC),
                }
            ),
            {},
        )
        assert await _service(service_session_factory).run_once()
    with service_session_factory() as session:
        events = list(
            session.scalars(
                select(Event).where(Event.category == "controller_temperature").order_by(Event.id)
            )
        )
        assert [(e.severity, e.after_json["roc_temperature_celsius"]) for e in events] == [
            ("warning", 98),
            ("critical", 106),
            ("info", 100),
            ("info", 90),
        ]
