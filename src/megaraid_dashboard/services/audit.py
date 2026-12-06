from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from megaraid_dashboard.db.event_metrics import stage_event_metric
from megaraid_dashboard.db.models import Event

AUDIT_CATEGORY_DRIVE_MARK_UBAD = "drive_mark_ubad"
AUDIT_CATEGORY_DRIVE_MARK_UGOOD = "drive_mark_ugood"
AUDIT_CATEGORY_DRIVE_SPIN_DOWN = "drive_spin_down"
AUDIT_CATEGORY_DRIVE_MAKE_HOT_SPARE = "drive_make_hot_spare"


def record_operator_action(
    session: Session,
    *,
    username: str,
    message: str,
    category: str = "operator_action",
    occurred_at: datetime | None = None,
) -> Event:
    """Record an info-level operator event, below the default notifier threshold."""
    resolved_occurred_at = occurred_at or datetime.now(UTC)
    if resolved_occurred_at.tzinfo is None or resolved_occurred_at.utcoffset() is None:
        msg = "occurred_at must be a timezone-aware UTC datetime"
        raise ValueError(msg)
    event = Event(
        outcome="change",
        category=category,
        severity="info",
        subject="Operator action",
        summary=message,
        occurred_at=resolved_occurred_at.astimezone(UTC),
        operator_username=username,
    )
    session.add(event)
    session.flush()
    stage_event_metric(session, severity=event.severity, category=event.category)
    return event
