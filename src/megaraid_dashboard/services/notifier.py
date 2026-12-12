from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from megaraid_dashboard.alerts import AlertMessage, AlertTransport
from megaraid_dashboard.config import Settings
from megaraid_dashboard.db.dao import (
    count_events_notified_since,
    get_maintenance_state,
    get_state,
    iter_pending_events,
    mark_event_notified,
    set_state,
)
from megaraid_dashboard.db.models import Event, EventDelivery
from megaraid_dashboard.services.firmware_alerts import (
    CATEGORY,
    SUPPRESS_MINUTES,
    batch_summary,
    notification_records,
)
from megaraid_dashboard.web.metrics import ALERTS_SENT_TOTAL

_LOG = structlog.get_logger(__name__)

_LOCK_PATH_DEFAULT = "/tmp/megaraid-dashboard-notifier.lock"
_SUBJECT_MAX_LENGTH = 200
_SMTP_RESUME = "smtp_resume_event_id"
_SMTP_BUDGET_SECONDS = 20
_CONTROLLER_LABEL = "LSI MegaRAID SAS9270CV-8i"
# RoC overheating is slow-moving; one reminder per day avoids noisy hourly repeats.
# Foreign-config detection is also slow-moving — once a foreign config has
# appeared, the operator is expected to act manually within hours/days, not
# minutes, so daily reminders are sufficient.
_PER_CATEGORY_SUPPRESS_MINUTES: dict[str, int] = {
    CATEGORY: SUPPRESS_MINUTES,
    "controller_temperature": 1440,
    "foreign_config_detected": 1440,
}
_NOTIFIER_HEALTH = True
_TELEGRAM_HEALTH = True


@dataclass(frozen=True)
class NotifierCycleResult:
    attempted: int
    sent: int
    deduplicated: int
    failed: int
    throttle_warning: bool


def run_notifier_cycle(
    session: Session,
    transport: AlertTransport,
    *,
    settings: Settings,
    now: datetime,
) -> NotifierCycleResult:
    if now.tzinfo is None or now.utcoffset() is None:
        msg = "now must be a timezone-aware UTC datetime"
        raise ValueError(msg)
    now_utc = now.astimezone(UTC)
    maintenance_state = get_maintenance_state(session, now=now_utc)
    if maintenance_state.active:
        _LOG.info(
            "notifier_skipped_for_maintenance",
            active_until=(
                maintenance_state.expires_at.isoformat()
                if maintenance_state.expires_at is not None
                else None
            ),
            started_by=maintenance_state.started_by,
        )
        return NotifierCycleResult(
            attempted=0,
            sent=0,
            deduplicated=0,
            failed=0,
            throttle_warning=False,
        )

    earliest_since = now_utc - timedelta(minutes=_max_suppress_window_minutes(settings))

    pending = list(
        iter_pending_events(
            session,
            severity_threshold=settings.alert_severity_threshold,
            since=earliest_since,
        )
    )

    trailing_hour_start = now_utc - timedelta(hours=1)
    notified_count = count_events_notified_since(session, since=trailing_hour_start)
    throttle_warning = notified_count > settings.alert_throttle_per_hour
    if throttle_warning:
        _LOG.warning(
            "notifier_throttle_warning",
            notified_count=notified_count,
            limit=settings.alert_throttle_per_hour,
        )

    attempted = 0
    sent = 0
    deduplicated = 0
    failed = 0

    # Yield to the next notifier cycle after a slow send. Resume at the next
    # candidate, so a repeatedly timing-out first message cannot starve the rest.
    resume = get_state(session, _SMTP_RESUME)
    if resume:
        index = next((i for i, row in enumerate(pending) if str(row.id) == resume), 0)
        pending = pending[index:] + pending[:index]
        set_state(session, _SMTP_RESUME, "")
    deadline = monotonic() + _SMTP_BUDGET_SECONDS
    for event in pending:
        if attempted and monotonic() >= deadline:
            set_state(session, _SMTP_RESUME, str(event.id))
            break
        event_since = now_utc - timedelta(minutes=_suppress_window_minutes(event, settings))
        if event.category != CATEGORY and _to_aware_utc(event.occurred_at) < event_since:
            continue
        attempted += 1
        if event.category != CATEGORY and _event_was_notified_recently(
            session, event, since=event_since
        ):
            session.add(
                EventDelivery(
                    event_id=event.id, channel="smtp", status="skipped", detail="duplicate"
                )
            )
            session.commit()
            deduplicated += 1
            _LOG.info(
                "notifier_event_deduplicated",
                event_id=event.id,
                severity=event.severity,
                category=event.category,
                subject=event.subject,
            )
            continue
        message = _build_alert_message(event)
        # Release the SQLite transaction before a potentially slow network call.
        session.commit()
        try:
            transport.send(message, to=settings.alert_to)
        except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
            failed += 1
            _LOG.error(
                "notifier_event_failed",
                event_id=event.id,
                error=str(exc),
                exc_info=True,
            )
            continue
        mark_event_notified(session, event.id, now_utc)
        session.commit()
        sent += 1
        ALERTS_SENT_TOTAL.inc()
        _LOG.info(
            "notifier_event_sent",
            event_id=event.id,
            severity=event.severity,
            category=event.category,
            subject=event.subject,
        )

    session.commit()
    result = NotifierCycleResult(
        attempted=attempted,
        sent=sent,
        deduplicated=deduplicated,
        failed=failed,
        throttle_warning=throttle_warning,
    )
    _record_notifier_health(result.failed == 0)
    return result


def get_notifier_health() -> bool:
    return _NOTIFIER_HEALTH and _TELEGRAM_HEALTH


def _record_notifier_health(ok: bool) -> None:
    global _NOTIFIER_HEALTH
    _NOTIFIER_HEALTH = ok


def _record_telegram_health(ok: bool) -> None:
    global _TELEGRAM_HEALTH
    _TELEGRAM_HEALTH = ok


def _suppress_window_minutes(event: Event, settings: Settings) -> int:
    return _PER_CATEGORY_SUPPRESS_MINUTES.get(
        event.category,
        settings.alert_suppress_window_minutes,
    )


def _max_suppress_window_minutes(settings: Settings) -> int:
    configured_windows = [
        settings.alert_suppress_window_minutes,
        *_PER_CATEGORY_SUPPRESS_MINUTES.values(),
    ]
    return max(configured_windows)


def _event_was_notified_recently(
    session: Session,
    event: Event,
    *,
    since: datetime,
) -> bool:
    if event.subject.startswith("PD "):
        after = event.after_json or {}
        serial = after.get("serial_number")
        if not serial or (event.before_json or {}).get("smart_alert") is False:
            return False
        # A different disk, recovery or state transition ends the old episode.
        prior = session.scalar(
            select(Event)
            .where(
                Event.category == event.category,
                Event.subject == event.subject,
                Event.id < event.id,
                ~select(EventDelivery.id)
                .where(
                    EventDelivery.event_id == Event.id,
                    EventDelivery.channel == "smtp",
                    EventDelivery.status == "skipped",
                )
                .exists(),
            )
            .order_by(Event.id.desc())
            .limit(1)
        )
        return bool(
            prior is not None
            and prior.notified_at is not None
            and prior.notified_at >= since
            and prior.severity == event.severity
            and (prior.after_json or {}).get("serial_number") == serial
            and (prior.after_json or {}).get("state") == after.get("state")
        )
    statement = (
        select(Event.id)
        .where(
            Event.severity == event.severity,
            Event.category == event.category,
            Event.subject == event.subject,
            Event.notified_at.is_not(None),
            Event.notified_at >= since,
            Event.id != event.id,
        )
        .limit(1)
    )
    return session.execute(statement).first() is not None


def _build_alert_message(event: Event) -> AlertMessage:
    subject = f"[MegaRAID {event.severity}] {event.category}: {event.subject}"[:_SUBJECT_MAX_LENGTH]
    occurred_utc = _to_aware_utc(event.occurred_at)
    occurred_utc_str = occurred_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    occurred_local_str = _format_europe_rome(occurred_utc)
    controller = _CONTROLLER_LABEL
    summary = event.summary
    if event.category == CATEGORY:
        controller = (event.after_json or {})["controller_serial"]
        records = notification_records(event)
        summary = batch_summary(len(records), records[0]["description"])
    body_text = (
        f"A {event.severity} event was recorded on the MegaRAID controller.\n"
        "\n"
        f"Severity:    {event.severity}\n"
        f"Category:    {event.category}\n"
        f"Subject:     {event.subject}\n"
        f"Summary:     {summary}\n"
        f"Occurred at: {occurred_utc_str} ({occurred_local_str})\n"
        f"Controller:  {controller}\n"
        "\n"
        "Do not reply. This mailbox is unmonitored.\n"
    )
    return AlertMessage(subject=subject, body_text=body_text)


def _to_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_europe_rome(value: datetime) -> str:
    try:
        localized = value.astimezone(ZoneInfo("Europe/Rome"))
    except ZoneInfoNotFoundError:
        localized = value
    return localized.strftime("%Y-%m-%d %H:%M:%S %Z")
