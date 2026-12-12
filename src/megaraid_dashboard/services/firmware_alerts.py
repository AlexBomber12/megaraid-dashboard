"""Advance one controller's firmware cursor in the snapshot transaction."""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy.orm import Session

from megaraid_dashboard.db.dao import get_state, record_event, set_state
from megaraid_dashboard.db.models import Event
from megaraid_dashboard.services.event_levels import firmware_level
from megaraid_dashboard.storcli.event_log import ControllerEvent

CATEGORY = "controller_firmware_alert"
SUPPRESS_MINUTES = 60
_CURSOR = "controller_log_alert_seq"
_SERIAL = "controller_log_alert_serial"
_PARTIAL = "controller_log_partial_sequences"
_INCIDENTS = "controller_log_alert_incidents"


def record_firmware_events(
    session: Session, records: Sequence[ControllerEvent], *, serial: str, now: datetime
) -> None:
    by_seq: dict[int, ControllerEvent] = {}
    incomplete = False
    for row in records:
        try:
            number = int(row.sequence, 16 if row.sequence.lower().startswith("0x") else 10)
            if number < 0:
                raise ValueError
        except ValueError:
            incomplete = True
            structlog.get_logger(__name__).warning("controller_log_invalid_sequence")
            continue
        by_seq[number] = row
    if incomplete and not by_seq:
        return
    highest = max(by_seq, default=-1)
    previous = get_state(session, _CURSOR)
    old_serial = get_state(session, _SERIAL)
    # Do not infer a reset from a damaged sample. Keep the last complete
    # cursor and remember valid records above it until the gap is repaired.
    partial = set(json.loads(get_state(session, _PARTIAL) or "[]"))
    if previous is None or old_serial != serial or (not incomplete and highest < int(previous)):
        if previous is not None:
            record_event(
                session,
                severity="info",
                outcome="change",
                category="system",
                subject="Controller log",
                summary="Controller event log sequence reset",
                before={"sequence": int(previous), "serial": old_serial},
                after={"sequence": highest, "serial": serial},
            )
        set_state(session, _SERIAL, serial)
        set_state(session, _INCIDENTS, "{}")
    elif highest < int(previous):
        return
    else:
        critical = [
            by_seq[n]
            for n in sorted(by_seq, reverse=True)
            if n > int(previous)
            and n not in partial
            and firmware_level(by_seq[n].event_class) == "critical"
        ]
        if critical:
            _record_batch(session, critical, now, serial)
        if incomplete:
            seen = {n for n in by_seq if n > int(previous)}
            set_state(session, _PARTIAL, json.dumps(sorted(partial | seen)[-1000:]))
            return
    if partial:
        set_state(session, _PARTIAL, "[]")
    set_state(session, _CURSOR, str(highest))


def notification_records(event: Event) -> list[dict[str, Any]]:
    after = event.after_json or {}
    sequences = set(after["notify_sequences"])
    return [row for row in after["records"] if row["sequence"] in sequences]


def batch_summary(count: int, description: str) -> str:
    summary = f"{count} critical controller log event(s): {description}"
    if count > 1:
        summary += f" (+{count - 1} more)"
    return summary


def _record_batch(
    session: Session, rows: list[ControllerEvent], now: datetime, serial: str
) -> None:
    stamp = now.timestamp()
    previous = json.loads(get_state(session, _INCIDENTS) or "{}")
    recent = {k: v for k, v in previous.items() if stamp - v[0] < SUPPRESS_MINUTES * 60}
    prior_window = recent.copy()
    admitted = []
    for row in reversed(rows):
        device = row.device_key
        if not device and row.locale == 0x20:
            device = "controller"
        if device and row.code:
            key = json.dumps([device, row.code.lower()])
            if key in prior_window and prior_window[key][1] >= row.event_class:
                continue
            recent[key] = [stamp, max(recent.get(key, [0, 0])[1], row.event_class)]
        admitted.append(row.sequence)
    record_event(
        session,
        severity="critical",
        outcome="problem",
        category=CATEGORY,
        subject="Controller log",
        summary=batch_summary(len(rows), rows[0].description),
        after={
            "controller_serial": serial,
            "records": [row.model_dump() for row in rows],
            "notify_sequences": admitted,
            "deliver": bool(admitted),
        },
    )
    set_state(session, _INCIDENTS, json.dumps(recent))
