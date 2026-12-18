from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from megaraid_dashboard.db.dao import current_snapshot_id
from megaraid_dashboard.db.models import ControllerSnapshot, Event
from megaraid_dashboard.services.event_levels import dashboard_level

EVENTS_PAGE_SIZE = 50
_CONTROLLER_LABEL = "LSI MegaRAID SAS9270CV-8i"
# Display names only: stored categories and filter query values stay unchanged.
_CATEGORY_LABELS = {
    "controller": "Controller",
    "controller_firmware_alert": "Controller Log Alert",
    "controller_alarm_setting_changed": "Alarm Setting",
    "pd_state": "Drive State",
    "vd_state": "Virtual Drive State",
    "cv_state": "CacheVault State",
    "smart_alert": "SMART Alert",
    "media_errors": "Media Errors",
    "other_errors": "Other Errors",
    "predictive_failures": "Predictive Failures",
    "temperature": "Drive Temperature",
    "controller_temperature": "Controller Temperature",
    "disk_space": "Disk Space",
    "system": "System",
    "operator_action": "Operator Action",
    "drive_mark_ubad": "Mark Bad",
    "drive_mark_ugood": "Mark Good",
    "drive_spin_down": "Spin Down",
    "drive_make_hot_spare": "Hot Spare",
    "controller_buzzer_silence": "Buzzer Silence",
    "controller_buzzer_disable": "Buzzer Disable",
    "controller_buzzer_enable": "Buzzer Enable",
    "foreign_config_detected": "Foreign Configuration",
    "consistency_check_inconsistency": "Consistency Check",
}


def category_label(category: str) -> str:
    """Human name of a stored event category; unknown keys still read as words."""
    return _CATEGORY_LABELS.get(category, category.replace("_", " ").title())


@dataclass(frozen=True)
class EventsCursor:
    before_occurred_at: datetime
    before_id: int

    @property
    def before_occurred_at_iso(self) -> str:
        return self.before_occurred_at.isoformat()


@dataclass(frozen=True)
class EventRow:
    id: int
    occurred_at: datetime
    severity: str
    severity_status: str
    category: str
    subject: str
    summary: str
    operator_username: str | None = None
    level: str = "unknown"

    @property
    def severity_label(self) -> str:
        return self.severity.capitalize()

    @property
    def category_label(self) -> str:
        return category_label(self.category)

    @property
    def show_subject(self) -> bool:
        """The subject is noise when the message already names it ("PD 252:6" vs "252:6")."""
        subject = self.subject.strip()
        if not subject:
            return False
        identifier = subject.removeprefix("PD ").strip()
        return subject not in self.summary and identifier not in self.summary


@dataclass(frozen=True)
class EventsPageViewModel:
    events: tuple[EventRow, ...]
    next_cursor: EventsCursor | None
    is_first_page: bool
    latest_captured_at: datetime | None
    controller_label: str
    category_filters: tuple[str, ...] = ()
    severity_filters: tuple[str, ...] = ()

    @property
    def latest_event_id(self) -> int:
        return self.events[0].id if self.events else 0

    @property
    def category_filter(self) -> str | None:
        return self.category_filters[0] if len(self.category_filters) == 1 else None


@dataclass(frozen=True)
class EventsFragmentViewModel:
    events: tuple[EventRow, ...]
    next_cursor: EventsCursor | None
    is_first_page: bool
    category_filters: tuple[str, ...] = ()
    severity_filters: tuple[str, ...] = ()

    @property
    def latest_event_id(self) -> int:
        return self.events[0].id if self.events else 0

    @property
    def category_filter(self) -> str | None:
        return self.category_filters[0] if len(self.category_filters) == 1 else None


def load_events_page(
    session: Session,
    *,
    page_size: int = EVENTS_PAGE_SIZE,
    before_occurred_at: datetime | None = None,
    before_id: int | None = None,
    categories: tuple[str, ...] = (),
    severities: tuple[str, ...] = (),
    category: str | None = None,
    controller_label: str = _CONTROLLER_LABEL,
) -> EventsPageViewModel:
    category_filters = _normalize_filters(_filter_inputs(categories, category))
    severity_filters = _normalize_filters(severities)
    fragment = load_events_fragment(
        session,
        page_size=page_size,
        before_occurred_at=before_occurred_at,
        before_id=before_id,
        categories=category_filters,
        severities=severity_filters,
    )
    latest_captured_at = _latest_captured_at(session) if fragment.is_first_page else None
    return EventsPageViewModel(
        events=fragment.events,
        next_cursor=fragment.next_cursor,
        is_first_page=fragment.is_first_page,
        latest_captured_at=latest_captured_at,
        controller_label=controller_label,
        category_filters=fragment.category_filters,
        severity_filters=fragment.severity_filters,
    )


def load_events_fragment(
    session: Session,
    *,
    page_size: int = EVENTS_PAGE_SIZE,
    before_occurred_at: datetime | None = None,
    before_id: int | None = None,
    categories: tuple[str, ...] = (),
    severities: tuple[str, ...] = (),
    category: str | None = None,
    since: int | None = None,
    ascending_ids: bool = False,
    controller_label: str = _CONTROLLER_LABEL,
) -> EventsFragmentViewModel:
    del controller_label
    if page_size < 1:
        msg = "page_size must be at least 1"
        raise ValueError(msg)
    if (before_occurred_at is None) != (before_id is None):
        msg = "before_occurred_at and before_id must be provided together"
        raise ValueError(msg)

    is_first_page = before_occurred_at is None and since is None
    resolved_before_occurred_at = (
        None if before_occurred_at is None else _require_aware_utc(before_occurred_at)
    )
    category_filters = _normalize_filters(_filter_inputs(categories, category))
    severity_filters = _normalize_filters(severities)
    statement = (
        select(Event).order_by(Event.occurred_at.desc(), Event.id.desc()).limit(page_size + 1)
    )
    if category_filters:
        statement = statement.where(Event.category.in_(category_filters))
    if severity_filters:
        statement = statement.where(Event.severity.in_(severity_filters))
    if since is not None:
        statement = statement.where(Event.id > since)
        if ascending_ids:
            statement = statement.order_by(None).order_by(Event.id)
    if resolved_before_occurred_at is not None and before_id is not None:
        statement = statement.where(
            or_(
                Event.occurred_at < resolved_before_occurred_at,
                and_(Event.occurred_at == resolved_before_occurred_at, Event.id < before_id),
            )
        )
    events = list(session.scalars(statement))
    visible_events = events[:page_size]
    rows = tuple(_event_row(event) for event in visible_events)
    next_cursor = None
    if len(events) > page_size:
        last_event = visible_events[-1]
        next_cursor = EventsCursor(
            before_occurred_at=_require_aware_utc(last_event.occurred_at),
            before_id=last_event.id,
        )

    return EventsFragmentViewModel(
        events=rows,
        next_cursor=next_cursor,
        is_first_page=is_first_page,
        category_filters=category_filters,
        severity_filters=severity_filters,
    )


def list_recent_events(session: Session, *, limit: int) -> list[Event]:
    if limit < 1:
        msg = "limit must be at least 1"
        raise ValueError(msg)
    return list(
        session.scalars(
            select(Event).order_by(Event.occurred_at.desc(), Event.id.desc()).limit(limit)
        )
    )


def count_events_by_category(session: Session) -> dict[str, int]:
    rows = session.execute(select(Event.category, func.count()).group_by(Event.category))
    return {str(category): int(count) for category, count in rows}


def event_filter_revision(counts: Mapping[str, int]) -> str:
    """Presentation revision of global counts, independent of the event-list cursor."""
    payload = json.dumps(dict(counts), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def event_severity_to_status(severity: str) -> str:
    # Info is not Healthy: it keeps the neutral info colour, never the optimal green.
    return {
        "info": "info",
        "warning": "warning",
        "critical": "critical",
    }.get(severity, "unknown")


def _event_row(event: Event) -> EventRow:
    severity = _normalize_event_severity(event.severity)
    return EventRow(
        id=event.id,
        occurred_at=_require_aware_utc(event.occurred_at),
        severity=severity,
        severity_status=event_severity_to_status(severity),
        category=event.category,
        subject=event.subject,
        summary=event.summary,
        level=dashboard_level(
            event.severity, event.outcome, event.category, event.operator_username
        ),
        operator_username=event.operator_username,
    )


def _normalize_event_severity(severity: str) -> str:
    return severity if severity in {"info", "warning", "critical"} else "unknown"


def _normalize_filters(values: tuple[str | None, ...]) -> tuple[str, ...]:
    normalized: list[str] = []
    for value in values:
        if value is None:
            continue
        stripped = value.strip()
        if stripped and stripped not in normalized:
            normalized.append(stripped)
    return tuple(normalized)


def _filter_inputs(values: tuple[str, ...], legacy_value: str | None) -> tuple[str | None, ...]:
    if legacy_value is None:
        return values
    return (*values, legacy_value)


def _latest_captured_at(session: Session) -> datetime | None:
    captured_at = session.scalar(
        select(ControllerSnapshot.captured_at).where(
            ControllerSnapshot.id == current_snapshot_id().scalar_subquery()
        )
    )
    return None if captured_at is None else _require_aware_utc(captured_at)


def _require_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        msg = "datetime must include a timezone"
        raise ValueError(msg)
    return value.astimezone(UTC)
