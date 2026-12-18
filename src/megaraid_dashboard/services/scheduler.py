from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import stat
from collections.abc import Awaitable, Callable
from copy import copy
from datetime import UTC, datetime, timedelta
from time import monotonic, time
from typing import Any

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from megaraid_dashboard.alerts import SmtpAlertTransport
from megaraid_dashboard.config import Settings
from megaraid_dashboard.db.dao import (
    clear_temp_state_for_slot,
    get_latest_snapshot,
    get_state,
    get_temp_state,
    insert_snapshot,
    record_event,
    set_state,
    upsert_temp_state,
)
from megaraid_dashboard.db.event_metrics import stage_event_metric
from megaraid_dashboard.db.models import ControllerSnapshot, Event
from megaraid_dashboard.db.retention import (
    downsample_to_daily,
    downsample_to_hourly,
    prune_hourly_metrics,
    prune_raw_snapshots,
)
from megaraid_dashboard.services.collector import collect_storcli_snapshot
from megaraid_dashboard.services.controller_log import ControllerLogReader
from megaraid_dashboard.services.disk_monitor import check_data_partition_free_space
from megaraid_dashboard.services.event_detector import DetectedEvent, EventDetector
from megaraid_dashboard.services.firmware_alerts import record_firmware_events
from megaraid_dashboard.services.notifier import (
    _LOCK_PATH_DEFAULT,
    _record_notifier_health,
    _record_telegram_health,
    run_notifier_cycle,
)
from megaraid_dashboard.services.telegram_notifier import run_telegram_cycle_async
from megaraid_dashboard.services.telegram_relevance import record_controller_temperature_clears
from megaraid_dashboard.storcli import StorcliError, StorcliSnapshot
from megaraid_dashboard.web.metrics import (
    COLLECTOR_CYCLE_DURATION,
    COLLECTOR_LAST_RUN_TIMESTAMP,
)

LOGGER = structlog.get_logger(__name__)

_COLLECTION_FAILED_PREFIX = "Collection failed:"
_MONITORING_STALE_PREFIX = "Monitoring stale:"
# A prolonged outage must be confirmed by several failed polls, not a single slow one.
_STALE_MIN_FAILED_POLLS = 3


def _utc_now() -> datetime:
    return datetime.now(UTC)


def get_last_collector_run_at() -> datetime | None:
    timestamp = _read_collector_last_run_timestamp()
    if timestamp <= 0.0:
        return None
    return datetime.fromtimestamp(timestamp, tz=UTC)


def _read_collector_last_run_timestamp() -> float:
    for metric in COLLECTOR_LAST_RUN_TIMESTAMP.collect():
        for sample in metric.samples:
            return float(sample.value)
    return 0.0


class CollectorService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        event_detector: EventDetector,
        controller_log: ControllerLogReader | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.controller_log = controller_log
        self.settings = settings
        self.session_factory = session_factory
        self.event_detector = event_detector
        self.clock = clock
        self._active_jobs: set[asyncio.Task[Any]] = set()
        self._active_jobs_idle = asyncio.Event()
        self._active_jobs_idle.set()
        self._write_lock = asyncio.Lock()

    async def run_once(self) -> bool:
        try:
            snapshot, raw_payload = await collect_storcli_snapshot(settings=self.settings)
        except (StorcliError, OSError, TimeoutError) as exc:
            await self._record_collection_failure(exc)
            return False

        try:
            async with self._write_lock:
                records = None
                if self.controller_log is not None:
                    try:
                        records = await asyncio.to_thread(
                            self.controller_log.read,
                            self.settings.storcli_path,
                            use_sudo=self.settings.storcli_use_sudo,
                            serial=snapshot.controller.serial_number,
                        )
                    except StorcliError as exc:
                        LOGGER.warning("controller_log_read_failed", error_type=type(exc).__name__)
                with self.session_factory() as session:
                    previous = get_latest_snapshot(session, as_of=snapshot.captured_at)
                    # Publish mutable detector state only after this snapshot commits.
                    detector = copy(self.event_detector)
                    roc_key = (
                        f"roc_level:{snapshot.controller.serial_number}:"
                        f"{detector.roc_temp_warning}:{detector.roc_temp_critical}:"
                        f"{detector.roc_temp_hysteresis}"
                    )
                    detector.roc_state = get_state(session, roc_key)
                    detector.set_temperature_states(
                        self._load_temperature_states(session, snapshot)
                    )
                    insert_snapshot(
                        session,
                        snapshot,
                        store_raw=self.settings.store_raw_snapshot_payload,
                        raw_payload=raw_payload,
                    )
                    record_controller_temperature_clears(
                        session,
                        temperature=snapshot.controller.roc_temperature_celsius,
                        captured_at=snapshot.captured_at,
                        settings=self.settings,
                    )
                    events = detector.detect(previous, snapshot)
                    if detector.roc_state is not None:
                        set_state(session, roc_key, detector.roc_state)
                    if self._latest_system_event_was_collection_failure(session):
                        events.append(
                            DetectedEvent(
                                severity="info",
                                category="system",
                                subject="Controller",
                                outcome="resolved",
                                summary="Collection recovered",
                                before=None,
                                after={"monitoring_outage": False},
                            )
                        )
                    for event in events:
                        record_event(
                            session,
                            outcome=event.outcome,
                            severity=event.severity,
                            category=event.category,
                            subject=event.subject,
                            summary=event.summary,
                            before=event.before,
                            after=event.after,
                        )
                    for temp_clear in detector.temperature_clears:
                        clear_temp_state_for_slot(
                            session,
                            enclosure_id=temp_clear.enclosure_id,
                            slot_id=temp_clear.slot_id,
                        )
                    for temp_update in detector.temperature_updates:
                        upsert_temp_state(
                            session,
                            enclosure_id=temp_update.enclosure_id,
                            slot_id=temp_update.slot_id,
                            serial_number=temp_update.serial_number,
                            state=temp_update.state,
                        )
                    if records is not None:
                        record_firmware_events(
                            session,
                            records,
                            serial=snapshot.controller.serial_number,
                            now=self.clock(),
                        )
                    session.commit()
                    self.event_detector = detector
                    LOGGER.info(
                        "collector_run_completed",
                        captured_at=snapshot.captured_at.isoformat(),
                        event_count=len(events),
                        physical_drive_count=len(snapshot.physical_drives),
                        virtual_drive_count=len(snapshot.virtual_drives),
                    )
        except Exception as exc:
            await self._record_collection_failure(exc, persistence=True)
            return False
        return True

    async def run_retention_once(self) -> None:
        try:
            async with self._write_lock:
                (
                    hourly_count,
                    daily_count,
                    raw_pruned_count,
                    hourly_pruned_count,
                ) = await asyncio.to_thread(self._run_retention_transaction)
            LOGGER.info(
                "retention_run_completed",
                hourly_count=hourly_count,
                daily_count=daily_count,
                raw_pruned_count=raw_pruned_count,
                hourly_pruned_count=hourly_pruned_count,
            )
        except Exception as exc:
            LOGGER.error("retention_run_failed", error_type=type(exc).__name__)

    def _run_retention_transaction(self) -> tuple[int, int, int, int]:
        with self.session_factory() as session:
            now = _require_aware_utc(self.clock())
            hourly_count = downsample_to_hourly(
                session,
                now_utc=now,
                retention_days=self.settings.metrics_raw_retention_days,
            )
            daily_count = downsample_to_daily(
                session,
                now_utc=now,
                retention_days=self.settings.metrics_hourly_retention_days,
            )
            raw_pruned_count = prune_raw_snapshots(
                session,
                now_utc=now,
                retention_days=self.settings.metrics_raw_retention_days,
            )
            hourly_pruned_count = prune_hourly_metrics(
                session,
                now_utc=now,
                retention_days=self.settings.metrics_hourly_retention_days,
            )
            session.commit()
            return hourly_count, daily_count, raw_pruned_count, hourly_pruned_count

    async def start(self) -> AsyncIOScheduler:
        scheduler = AsyncIOScheduler(timezone=UTC)
        scheduler.add_job(
            self._run_once_job,
            "interval",
            seconds=self.settings.metrics_interval_seconds,
            id="metrics_collector",
            replace_existing=True,
            misfire_grace_time=60,
            coalesce=True,
            max_instances=1,
        )
        scheduler.add_job(
            self._run_retention_job,
            "cron",
            hour=3,
            minute=30,
            timezone=UTC,
            id="metrics_retention",
            replace_existing=True,
            misfire_grace_time=60,
            coalesce=True,
            max_instances=1,
        )
        scheduler.add_job(
            self._run_notifier_job,
            "interval",
            seconds=60,
            id="event_notifier",
            replace_existing=True,
            misfire_grace_time=60,
            coalesce=True,
            max_instances=1,
        )
        scheduler.add_job(
            self._run_disk_space_monitor_job,
            "interval",
            minutes=self.settings.disk_check_interval_minutes,
            id="disk_space_monitor",
            replace_existing=True,
            misfire_grace_time=60,
            coalesce=True,
            max_instances=1,
        )
        scheduler.start()
        return scheduler

    async def shutdown(self, scheduler: AsyncIOScheduler) -> None:
        if scheduler.running:
            scheduler.pause()
            await asyncio.sleep(0)
        await self._wait_for_active_jobs()
        if not scheduler.running:
            return
        scheduler.shutdown(wait=False)
        await asyncio.sleep(0)

    async def _run_once_job(self) -> None:
        await self._run_tracked_job(self._run_collector_cycle)

    async def _run_collector_cycle(self) -> None:
        start = monotonic()
        successful = False
        try:
            successful = await self.run_once()
        finally:
            elapsed = monotonic() - start
            COLLECTOR_CYCLE_DURATION.set(elapsed)
            if successful:
                COLLECTOR_LAST_RUN_TIMESTAMP.set(time())
            LOGGER.info(
                "collector_cycle_metrics_recorded",
                duration_seconds=elapsed,
                successful=successful,
            )

    async def _run_retention_job(self) -> None:
        await self._run_tracked_job(self.run_retention_once)

    async def _run_notifier_job(self) -> None:
        await self._run_tracked_job(self._run_notifier_once)

    async def _run_disk_space_monitor_job(self) -> None:
        await self._run_tracked_job(self._run_disk_space_monitor_once)

    async def _run_disk_space_monitor_once(self) -> None:
        async with self._write_lock:
            await asyncio.to_thread(self._run_disk_space_monitor_transaction)

    def _run_disk_space_monitor_transaction(self) -> None:
        with self.session_factory() as session:
            events = check_data_partition_free_space(
                session,
                settings=self.settings,
                now=self.clock(),
            )
            for event in events:
                session.add(event)
                stage_event_metric(session, severity=event.severity, category=event.category)
            if events:
                session.commit()

    async def _run_notifier_once(self) -> None:
        await self._run_notifier_cycle_with_lock()

    async def _run_notifier_cycle_with_lock(self) -> None:
        lock_fd = _try_acquire_notifier_lock(_LOCK_PATH_DEFAULT)
        if lock_fd is None:
            LOGGER.info("notifier_overlap_skipped", lock_path=_LOCK_PATH_DEFAULT)
            return
        try:
            # Keep the process lock throughout both phases. Telegram takes the shared
            # write lock only for DB work; its bounded network I/O runs without it.
            if self.settings.telegram_enabled:
                with self.session_factory() as session:
                    try:
                        await run_telegram_cycle_async(
                            session,
                            settings=self.settings,
                            now=self.clock(),
                            database_lock=self._write_lock,
                            clock=self.clock,
                        )
                    except Exception as exc:
                        _record_telegram_health(False)
                        LOGGER.error(
                            "telegram_notifier_cycle_failed", error_type=type(exc).__name__
                        )
            # The process lock still serializes mail workers. SMTP commits each
            # DB phase before network I/O and uses its own worker-thread session.
            await asyncio.to_thread(self._run_smtp_cycle)
        finally:
            _release_notifier_lock(lock_fd)

    def _run_smtp_cycle(self) -> None:
        transport = SmtpAlertTransport(self.settings)
        with self.session_factory() as session:
            try:
                run_notifier_cycle(
                    session,
                    transport,
                    settings=self.settings,
                    now=self.clock(),
                )
            except Exception as exc:
                _record_notifier_health(False)
                LOGGER.error("notifier_cycle_failed", error_type=type(exc).__name__)

    async def _run_tracked_job(self, job: Callable[[], Awaitable[None]]) -> None:
        task = asyncio.current_task()
        if task is None:
            await job()
            return

        self._active_jobs_idle.clear()
        self._active_jobs.add(task)
        try:
            await job()
        finally:
            self._active_jobs.discard(task)
            if not self._active_jobs:
                self._active_jobs_idle.set()

    async def _wait_for_active_jobs(self) -> None:
        while self._active_jobs:
            await self._active_jobs_idle.wait()

    async def _record_collection_failure(
        self, exc: BaseException, *, persistence: bool = False
    ) -> None:
        # Never pass exception text or traceback locals (settings, SQL parameters,
        # controller output) to renderers or to the persistent event stream.
        reason = (
            "database write failed during snapshot processing"
            if persistence
            else "controller collection failed"
        )
        try:
            async with self._write_lock:
                with self.session_factory() as session:
                    # A single failed poll often recovers on the next cycle, so it is only a
                    # warning; a confirmed outage is reported once as a critical event.
                    failure = record_event(
                        session,
                        severity="warning",
                        category="system",
                        subject="Controller",
                        outcome="problem",
                        summary=f"{_COLLECTION_FAILED_PREFIX} {type(exc).__name__}: {reason}",
                    )
                    stale_summary = self._monitoring_stale_summary(session, failure)
                    if stale_summary is not None:
                        record_event(
                            session,
                            severity="critical",
                            category="system",
                            subject="Controller",
                            outcome="problem",
                            summary=stale_summary,
                            after={"monitoring_outage": True},
                        )
                    session.commit()
        except Exception as record_error:
            LOGGER.error(
                "collection_failure_event_record_failed",
                error_type=type(exc).__name__,
                record_error_type=type(record_error).__name__,
                reason=reason,
            )
            return

        LOGGER.error(
            "collection_failed",
            error_type=type(exc).__name__,
            reason=reason,
        )

    def _load_temperature_states(
        self,
        session: Session,
        snapshot: StorcliSnapshot,
    ) -> dict[tuple[int, int, str], str]:
        states: dict[tuple[int, int, str], str] = {}
        for drive in snapshot.physical_drives:
            temp_state = get_temp_state(
                session,
                enclosure_id=drive.enclosure_id,
                slot_id=drive.slot_id,
                serial_number=drive.serial_number,
            )
            if temp_state is not None:
                states[(drive.enclosure_id, drive.slot_id, drive.serial_number)] = temp_state.state
        return states

    def _latest_system_event_was_collection_failure(self, session: Session) -> bool:
        event = session.scalars(
            select(Event)
            .where(
                Event.category == "system",
                Event.subject == "Controller",
                Event.summary.startswith(_COLLECTION_FAILED_PREFIX)
                | Event.summary.startswith(_MONITORING_STALE_PREFIX)
                | (Event.summary == "Collection recovered"),
            )
            .order_by(Event.occurred_at.desc(), Event.id.desc())
            .limit(1)
        ).one_or_none()
        return event is not None and event.summary.startswith(
            (_COLLECTION_FAILED_PREFIX, _MONITORING_STALE_PREFIX)
        )

    def _monitoring_stale_summary(self, session: Session, failure: Event) -> str | None:
        """Return a summary when collection has failed long enough to call the data stale."""
        last_success = session.scalar(
            select(func.max(ControllerSnapshot.captured_at)).where(
                ControllerSnapshot.captured_at <= failure.occurred_at
            )
        )
        failures = select(Event.occurred_at).where(
            Event.occurred_at <= failure.occurred_at,
            Event.category == "system",
            Event.summary.startswith(_COLLECTION_FAILED_PREFIX),
        )
        if last_success is not None:
            failures = failures.where(Event.occurred_at > last_success)
        failure_times = list(session.scalars(failures))
        if len(failure_times) < _STALE_MIN_FAILED_POLLS:
            return None
        stale_since = _require_aware_utc(last_success or min(failure_times))
        stale_for = _require_aware_utc(failure.occurred_at) - stale_since
        if stale_for < timedelta(minutes=self.settings.collector_stale_alert_minutes):
            return None
        already_reported = session.scalar(
            select(Event.id)
            .where(
                Event.category == "system",
                Event.summary.startswith(_MONITORING_STALE_PREFIX),
                Event.occurred_at > stale_since,
                Event.occurred_at <= failure.occurred_at,
            )
            .limit(1)
        )
        if already_reported is not None:
            return None
        return (
            f"{_MONITORING_STALE_PREFIX} no successful collection for "
            f"{int(stale_for.total_seconds() // 60)} min ({len(failure_times)} failed polls); "
            "RAID state is unknown"
        )


def _require_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        msg = "naive datetimes are not allowed; use timezone-aware UTC datetimes"
        raise ValueError(msg)
    return value.astimezone(UTC)


def _try_acquire_notifier_lock(lock_path: str) -> int | None:
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    try:
        lock_fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"notifier lock path must not be a symlink: {lock_path}"
            raise RuntimeError(msg) from exc
        raise
    try:
        _validate_notifier_lock_file(lock_fd, lock_path)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        return None
    except Exception:
        os.close(lock_fd)
        raise

    os.ftruncate(lock_fd, 0)
    os.write(lock_fd, str(os.getpid()).encode("ascii"))
    return lock_fd


def _validate_notifier_lock_file(lock_fd: int, lock_path: str) -> None:
    lock_stat = os.fstat(lock_fd)
    if not stat.S_ISREG(lock_stat.st_mode):
        msg = f"notifier lock path must be a regular file: {lock_path}"
        raise RuntimeError(msg)
    if lock_stat.st_uid != os.getuid():
        msg = f"notifier lock path must be owned by the current user: {lock_path}"
        raise RuntimeError(msg)
    if lock_stat.st_nlink != 1:
        msg = f"notifier lock path must not have hard links: {lock_path}"
        raise RuntimeError(msg)


def _release_notifier_lock(lock_fd: int) -> None:
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)
