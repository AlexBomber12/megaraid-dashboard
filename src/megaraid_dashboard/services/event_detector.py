from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import structlog

from megaraid_dashboard.db.models import ControllerSnapshot, PhysicalDriveSnapshot
from megaraid_dashboard.storcli import (
    CacheVault,
    ForeignConfig,
    PhysicalDrive,
    StorcliSnapshot,
    VirtualDrive,
)
from megaraid_dashboard.storcli.states import normalized_state

_LOG = structlog.get_logger(__name__)

DriveKey = tuple[int, int, str]
SlotKey = tuple[int, int]

TEMP_STATE_OK = "ok"
TEMP_STATE_WARNING = "warning"
TEMP_STATE_CRITICAL = "critical"


@dataclass(frozen=True)
class DetectedEvent:
    outcome: str
    severity: str
    category: str
    subject: str
    summary: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


@dataclass(frozen=True)
class TempStateUpdate:
    enclosure_id: int
    slot_id: int
    serial_number: str
    state: str


@dataclass(frozen=True)
class TempStateClear:
    enclosure_id: int
    slot_id: int


class EventDetector:
    def __init__(
        self,
        *,
        temp_warning: int,
        temp_critical: int,
        temp_hysteresis: int,
        roc_temp_warning: int,
        roc_temp_critical: int,
        roc_temp_hysteresis: int,
        cv_capacitance_warning_percent: int = 70,
    ) -> None:
        self.temp_warning = temp_warning
        self.temp_critical = temp_critical
        self.temp_hysteresis = temp_hysteresis
        self.roc_temp_warning = roc_temp_warning
        self.roc_temp_critical = roc_temp_critical
        self.roc_temp_hysteresis = roc_temp_hysteresis
        self.cv_capacitance_warning_percent = cv_capacitance_warning_percent
        self._temperature_states: dict[DriveKey, str] = {}
        self._temperature_updates: dict[DriveKey, str] = {}
        self._temperature_clears: set[SlotKey] = set()
        # The DB schema does not track foreign-config presence, so this
        # detector instance tracks the last observed value in memory across
        # cycles. After a process restart the value resets to None, which
        # treats the next cycle's presence as a fresh detection — that
        # re-emit on restart is intentional, since operators want a renewed
        # warning every time a process comes up while foreign config is
        # present on the controller.
        self._previous_foreign_config_present: bool | None = None

    def set_temperature_states(self, states: dict[DriveKey, str]) -> None:
        self._temperature_states = dict(states)

    @property
    def temperature_updates(self) -> list[TempStateUpdate]:
        return [
            TempStateUpdate(
                enclosure_id=enclosure_id,
                slot_id=slot_id,
                serial_number=serial_number,
                state=state,
            )
            for (enclosure_id, slot_id, serial_number), state in sorted(
                self._temperature_updates.items()
            )
        ]

    @property
    def temperature_clears(self) -> list[TempStateClear]:
        return [
            TempStateClear(enclosure_id=enclosure_id, slot_id=slot_id)
            for enclosure_id, slot_id in sorted(self._temperature_clears)
        ]

    def detect(
        self,
        previous: ControllerSnapshot | None,
        current: StorcliSnapshot,
    ) -> list[DetectedEvent]:
        self._temperature_updates = {}
        self._temperature_clears = set()
        events: list[DetectedEvent] = []
        replaced_slots: set[SlotKey] = set()

        if previous is not None:
            events.extend(self._detect_controller(previous, current))
            events.extend(self._detect_virtual_drives(previous, current))
            replacement_events, replaced_slots = self._detect_drive_replacements(
                previous,
                current,
            )
            events.extend(replacement_events)
            events.extend(self._detect_physical_drives(previous, current, replaced_slots))
            events.extend(self._detect_cachevault(previous, current))
        else:
            events.extend(self._detect_baseline(current))

        events.extend(self._detect_roc_temperature(previous, current))
        events.extend(self._detect_temperatures(previous, current, replaced_slots))
        events.extend(self._detect_foreign_config(current.foreign_config))
        # Persist disk identity with the event, beyond raw-snapshot retention. A slot
        # can contain a different disk by the time a queued notification is delivered.
        serials = {
            _physical_drive_subject(drive): drive.serial_number for drive in current.physical_drives
        }
        return [
            replace(event, after={**(event.after or {}), "serial_number": serials[event.subject]})
            if event.subject in serials
            else event
            for event in events
        ]

    def _detect_foreign_config(
        self,
        current: ForeignConfig | None,
    ) -> list[DetectedEvent]:
        """Emit on transitions of foreign-config presence.

        Emits a warning when foreign config newly appears (False -> True) and
        an info "cleared" event on the reverse transition. ``current is None``
        means the probe failed and presence is unknown — preserve the last
        known state and emit nothing, so a transient probe failure does not
        produce a misleading clear/re-detect pair. State is stored on the
        detector instance, so a process restart re-emits on the next cycle if
        foreign config is still present — that re-emit is intentional.
        """
        if current is None:
            return []
        previous_present = self._previous_foreign_config_present
        current_present = current.present
        events: list[DetectedEvent] = []
        if current_present and not previous_present:
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="warning",
                    category="foreign_config_detected",
                    subject="Controller foreign config",
                    summary=(
                        f"Foreign configuration detected: {current.dg_count} DG, "
                        f"{current.drive_count} drives ({current.digest})"
                    ),
                    before=None,
                    after={
                        "present": True,
                        "dg_count": current.dg_count,
                        "drive_count": current.drive_count,
                        "digest": current.digest,
                    },
                )
            )
        elif previous_present and not current_present:
            events.append(
                DetectedEvent(
                    outcome="resolved",
                    severity="info",
                    category="foreign_config_detected",
                    subject="Controller foreign config",
                    summary="Foreign configuration cleared",
                    before={"present": True},
                    after={"present": False},
                )
            )
        self._previous_foreign_config_present = current_present
        return events

    def _detect_baseline(self, current: StorcliSnapshot) -> list[DetectedEvent]:
        events: list[DetectedEvent] = []
        for virtual_drive in current.virtual_drives:
            new_drive_event = _new_virtual_drive_event(virtual_drive)
            if new_drive_event is not None:
                events.append(new_drive_event)
        for physical_drive in current.physical_drives:
            events.extend(_new_physical_drive_events(physical_drive))
        if current.cachevault is not None:
            events.extend(self._new_cachevault_events(current.cachevault))
        elif not current.controller.cv_present:
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="critical",
                    category="cv_state",
                    subject="CacheVault",
                    summary="CacheVault is not detected",
                    before=None,
                    after={"present": False},
                )
            )
        return events

    def _detect_controller(
        self,
        previous: ControllerSnapshot,
        current: StorcliSnapshot,
    ) -> list[DetectedEvent]:
        current_alarm = current.controller.alarm_state
        if previous.alarm_state == current_alarm:
            return []
        return [
            DetectedEvent(
                outcome="change",
                severity="info",
                category="controller_alarm_setting_changed",
                subject="Controller",
                summary=(
                    f"Controller buzzer setting changed from {previous.alarm_state} "
                    f"to {current_alarm}"
                ),
                before={"alarm_state": previous.alarm_state},
                after={"alarm_state": current_alarm},
            )
        ]

    def _detect_roc_temperature(
        self,
        previous: ControllerSnapshot | None,
        current: StorcliSnapshot,
    ) -> list[DetectedEvent]:
        previous_temperature = previous.roc_temperature_celsius if previous is not None else None
        current_temperature = current.controller.roc_temperature_celsius
        if current_temperature is None:
            _LOG.info(
                "roc_temperature_unavailable",
                previous_roc_temperature_celsius=previous_temperature,
                current_roc_temperature_celsius=current_temperature,
            )
            return []

        events: list[DetectedEvent] = []
        if previous_temperature is None:
            if current_temperature >= self.roc_temp_warning:
                events.append(
                    _roc_temperature_event(
                        severity="warning",
                        summary=(
                            f"RoC temperature {current_temperature} C reached warning "
                            f"threshold ({self.roc_temp_warning} C) after unavailable sample"
                        ),
                        previous_temperature=previous_temperature,
                        current_temperature=current_temperature,
                    )
                )
            if current_temperature >= self.roc_temp_critical:
                events.append(
                    _roc_temperature_event(
                        severity="critical",
                        summary=(
                            f"RoC temperature {current_temperature} C reached critical "
                            f"threshold ({self.roc_temp_critical} C) after unavailable sample"
                        ),
                        previous_temperature=previous_temperature,
                        current_temperature=current_temperature,
                    )
                )
            return events

        if previous_temperature < self.roc_temp_warning <= current_temperature:
            events.append(
                _roc_temperature_event(
                    severity="warning",
                    summary=(
                        f"RoC temperature {current_temperature} C crossed warning "
                        f"threshold ({self.roc_temp_warning} C)"
                    ),
                    previous_temperature=previous_temperature,
                    current_temperature=current_temperature,
                )
            )
        if previous_temperature < self.roc_temp_critical <= current_temperature:
            events.append(
                _roc_temperature_event(
                    severity="critical",
                    summary=(
                        f"RoC temperature {current_temperature} C crossed critical "
                        f"threshold ({self.roc_temp_critical} C)"
                    ),
                    previous_temperature=previous_temperature,
                    current_temperature=current_temperature,
                )
            )
        if (
            previous_temperature >= self.roc_temp_critical
            and current_temperature <= self.roc_temp_critical - self.roc_temp_hysteresis
        ):
            events.append(
                _roc_temperature_event(
                    severity="info",
                    summary=f"RoC temperature {current_temperature} C cleared critical threshold",
                    previous_temperature=previous_temperature,
                    current_temperature=current_temperature,
                )
            )
        if (
            previous_temperature >= self.roc_temp_warning
            and current_temperature <= self.roc_temp_warning - self.roc_temp_hysteresis
        ):
            events.append(
                _roc_temperature_event(
                    severity="info",
                    summary=f"RoC temperature {current_temperature} C cleared warning threshold",
                    previous_temperature=previous_temperature,
                    current_temperature=current_temperature,
                )
            )
        return events

    def _detect_virtual_drives(
        self,
        previous: ControllerSnapshot,
        current: StorcliSnapshot,
    ) -> list[DetectedEvent]:
        current_by_id = {
            virtual_drive.vd_id: virtual_drive for virtual_drive in current.virtual_drives
        }
        previous_ids = {virtual_drive.vd_id for virtual_drive in previous.virtual_drives}
        events: list[DetectedEvent] = []
        for previous_drive in previous.virtual_drives:
            current_drive = current_by_id.get(previous_drive.vd_id)
            if current_drive is None:
                events.append(
                    _presence_event(
                        category="vd_state",
                        subject=f"VD {previous_drive.vd_id}",
                        present=False,
                        state="Offline",
                        previous_state=previous_drive.state,
                    )
                )
                continue
            if normalized_state(previous_drive.state) == normalized_state(current_drive.state):
                continue
            severity = virtual_drive_state_severity(current_drive.state)
            events.append(
                DetectedEvent(
                    outcome="resolved" if severity == "info" else "problem",
                    severity=severity,
                    category="vd_state",
                    subject=f"VD {previous_drive.vd_id}",
                    summary=(
                        f"VD {previous_drive.vd_id} state changed from "
                        f"{previous_drive.state} to {current_drive.state}"
                    ),
                    before={"state": previous_drive.state},
                    after={"state": current_drive.state},
                )
            )
        for current_drive in current.virtual_drives:
            if current_drive.vd_id in previous_ids:
                continue
            events.append(
                _presence_event(
                    category="vd_state",
                    subject=f"VD {current_drive.vd_id}",
                    present=True,
                    state=current_drive.state,
                )
            )
            new_drive_event = _new_virtual_drive_event(current_drive)
            if new_drive_event is not None:
                events.append(new_drive_event)
        return events

    def _detect_drive_replacements(
        self,
        previous: ControllerSnapshot,
        current: StorcliSnapshot,
    ) -> tuple[list[DetectedEvent], set[SlotKey]]:
        previous_by_slot = {
            (drive.enclosure_id, drive.slot_id): drive for drive in previous.physical_drives
        }
        current_slots = {(drive.enclosure_id, drive.slot_id) for drive in current.physical_drives}
        events: list[DetectedEvent] = []
        replaced_slots: set[SlotKey] = set()
        for slot_key, absent_drive in previous_by_slot.items():
            if slot_key not in current_slots:
                self._temperature_clears.add(slot_key)
                events.append(
                    _presence_event(
                        category="pd_state",
                        subject=_physical_drive_subject(absent_drive),
                        present=False,
                        state="Missing",
                        previous_state=absent_drive.state,
                        serial=absent_drive.serial_number,
                    )
                )

        for current_drive in current.physical_drives:
            slot_key = (current_drive.enclosure_id, current_drive.slot_id)
            previous_drive = previous_by_slot.get(slot_key)
            if previous_drive is None:
                self._temperature_clears.add(slot_key)
                replaced_slots.add(slot_key)
                events.append(
                    _presence_event(
                        category="pd_state",
                        subject=_physical_drive_subject(current_drive),
                        present=True,
                        state=current_drive.state,
                        serial=current_drive.serial_number,
                    )
                )
                continue
            if previous_drive.serial_number == current_drive.serial_number:
                continue
            replaced_slots.add(slot_key)
            self._temperature_clears.add(slot_key)
            events.append(
                DetectedEvent(
                    outcome="change",
                    severity="info",
                    category="pd_state",
                    subject=_physical_drive_subject(current_drive),
                    summary=(
                        "Drive replaced: "
                        f"{previous_drive.serial_number} -> {current_drive.serial_number}"
                    ),
                    before={"serial_number": previous_drive.serial_number},
                    after={"serial_number": current_drive.serial_number},
                )
            )
        return events, replaced_slots

    def _detect_physical_drives(
        self,
        previous: ControllerSnapshot,
        current: StorcliSnapshot,
        replaced_slots: set[SlotKey],
    ) -> list[DetectedEvent]:
        previous_by_slot = {
            (drive.enclosure_id, drive.slot_id): drive for drive in previous.physical_drives
        }
        events: list[DetectedEvent] = []
        for current_drive in current.physical_drives:
            slot_key = (current_drive.enclosure_id, current_drive.slot_id)
            previous_drive = previous_by_slot.get(slot_key)
            if previous_drive is None:
                events.extend(_new_physical_drive_events(current_drive))
                continue
            if slot_key in replaced_slots:
                if normalized_state(previous_drive.state) != normalized_state(current_drive.state):
                    events.append(_physical_drive_state_event(previous_drive, current_drive))
                    events.extend(_new_counter_events(current_drive))
                    if current_drive.smart_alert:
                        events.append(_smart_alert_event(None, current_drive))
                else:
                    events.extend(_new_physical_drive_events(current_drive))
                continue
            if normalized_state(previous_drive.state) != normalized_state(current_drive.state):
                events.append(_physical_drive_state_event(previous_drive, current_drive))
            events.extend(_counter_events(previous_drive, current_drive))
            if current_drive.smart_alert and not previous_drive.smart_alert:
                events.append(_smart_alert_event(previous_drive.smart_alert, current_drive))
        return events

    def _detect_temperatures(
        self,
        previous: ControllerSnapshot | None,
        current: StorcliSnapshot,
        replaced_slots: set[SlotKey],
    ) -> list[DetectedEvent]:
        events: list[DetectedEvent] = []
        previous_states = self._temperature_states_from_previous(previous)
        for drive in current.physical_drives:
            if drive.temperature_celsius is None:
                continue
            key = _drive_key(drive)
            slot_key = (drive.enclosure_id, drive.slot_id)
            initial_state = (
                TEMP_STATE_OK
                if slot_key in replaced_slots
                else self._temperature_states.get(key, previous_states.get(key, TEMP_STATE_OK))
            )
            next_events, next_state = self._temperature_transitions(drive, initial_state)
            events.extend(next_events)
            self._temperature_updates[key] = next_state
        return events

    def _temperature_states_from_previous(
        self,
        previous: ControllerSnapshot | None,
    ) -> dict[DriveKey, str]:
        if previous is None:
            return {}
        return {
            (drive.enclosure_id, drive.slot_id, drive.serial_number): (
                self._temperature_state_from_reading(drive.temperature_celsius)
            )
            for drive in previous.physical_drives
            if drive.temperature_celsius is not None
        }

    def _temperature_state_from_reading(self, temperature_celsius: int | None) -> str:
        if temperature_celsius is None:
            return TEMP_STATE_OK
        if temperature_celsius >= self.temp_critical:
            return TEMP_STATE_CRITICAL
        if temperature_celsius >= self.temp_warning:
            return TEMP_STATE_WARNING
        return TEMP_STATE_OK

    def _temperature_transitions(
        self,
        drive: PhysicalDrive,
        initial_state: str,
    ) -> tuple[list[DetectedEvent], str]:
        state = initial_state
        events: list[DetectedEvent] = []
        temperature = drive.temperature_celsius
        if temperature is None:
            return events, state

        while True:
            if state == TEMP_STATE_OK and temperature >= self.temp_warning:
                next_state = TEMP_STATE_WARNING
                events.append(
                    _temperature_event(
                        drive,
                        severity="warning",
                        summary=f"Temperature reached warning threshold: {temperature} C",
                        before_state=state,
                        after_state=next_state,
                    )
                )
                state = next_state
                continue
            if state == TEMP_STATE_WARNING and temperature >= self.temp_critical:
                next_state = TEMP_STATE_CRITICAL
                events.append(
                    _temperature_event(
                        drive,
                        severity="critical",
                        summary=f"Temperature reached critical threshold: {temperature} C",
                        before_state=state,
                        after_state=next_state,
                    )
                )
                state = next_state
                continue
            if state == TEMP_STATE_CRITICAL and temperature < (
                self.temp_critical - self.temp_hysteresis
            ):
                next_state = TEMP_STATE_WARNING
                events.append(
                    _temperature_event(
                        drive,
                        severity="info",
                        summary=f"Temperature back below critical: {temperature} C",
                        before_state=state,
                        after_state=next_state,
                    )
                )
                state = next_state
                continue
            if state == TEMP_STATE_WARNING and temperature < (
                self.temp_warning - self.temp_hysteresis
            ):
                next_state = TEMP_STATE_OK
                events.append(
                    _temperature_event(
                        drive,
                        severity="info",
                        summary=f"Temperature back to normal: {temperature} C",
                        before_state=state,
                        after_state=next_state,
                    )
                )
                state = next_state
                continue
            return events, state

    def _detect_cachevault(
        self,
        previous: ControllerSnapshot,
        current: StorcliSnapshot,
    ) -> list[DetectedEvent]:
        events: list[DetectedEvent] = []
        previous_cachevault = previous.cachevault
        current_cachevault = current.cachevault
        # Legacy snapshots may have a failed CV probe but a positive controller flag.
        # This is unknown, never absence. New collector snapshots reject this combination.
        if current_cachevault is None and current.controller.cv_present:
            return []
        if current_cachevault is None:
            if previous_cachevault is None and not previous.cv_present:
                return []
            before: dict[str, Any] = {"present": True}
            if previous_cachevault is not None:
                before["state"] = previous_cachevault.state
            return [
                DetectedEvent(
                    outcome="problem",
                    severity="critical",
                    category="cv_state",
                    subject="CacheVault",
                    summary="CacheVault no longer detected",
                    before=before,
                    after={"present": False},
                )
            ]
        if previous_cachevault is None:
            if not previous.cv_present:
                events.append(
                    DetectedEvent(
                        outcome="resolved",
                        severity="info",
                        category="cv_state",
                        subject="CacheVault",
                        summary="CacheVault detected",
                        before={"present": False},
                        after={"present": True, "state": current_cachevault.state},
                    )
                )
            events.extend(self._new_cachevault_events(current_cachevault))
            return events

        if normalized_state(previous_cachevault.state) != normalized_state(
            current_cachevault.state
        ):
            events.append(
                DetectedEvent(
                    outcome="resolved"
                    if _cachevault_state_severity(current_cachevault.state) == "info"
                    else "problem",
                    severity=_cachevault_state_severity(current_cachevault.state),
                    category="cv_state",
                    subject="CacheVault",
                    summary=(
                        "CacheVault state changed from "
                        f"{previous_cachevault.state} to {current_cachevault.state}"
                    ),
                    before={"state": previous_cachevault.state},
                    after={"state": current_cachevault.state},
                )
            )
        if current_cachevault.replacement_required and not previous_cachevault.replacement_required:
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="critical",
                    category="cv_state",
                    subject="CacheVault",
                    summary="CacheVault replacement required",
                    before={"replacement_required": previous_cachevault.replacement_required},
                    after={"replacement_required": current_cachevault.replacement_required},
                )
            )
        previous_capacitance = previous_cachevault.capacitance_percent
        current_capacitance = current_cachevault.capacitance_percent
        if (
            current_capacitance is not None
            and current_capacitance < self.cv_capacitance_warning_percent
            and (
                previous_capacitance is None
                or previous_capacitance >= self.cv_capacitance_warning_percent
            )
        ):
            previous_value = (
                "unknown" if previous_capacitance is None else f"{previous_capacitance}%"
            )
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="warning",
                    category="cv_state",
                    subject="CacheVault",
                    summary=(
                        "CacheVault capacitance dropped below "
                        f"{self.cv_capacitance_warning_percent}%: "
                        f"{previous_value} -> {current_capacitance}%"
                    ),
                    before={"capacitance_percent": previous_capacitance},
                    after={"capacitance_percent": current_capacitance},
                )
            )
        return events

    def _new_cachevault_events(self, cachevault: CacheVault) -> list[DetectedEvent]:
        events: list[DetectedEvent] = []
        state_severity = _cachevault_state_severity(cachevault.state)
        if state_severity != "info":
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity=state_severity,
                    category="cv_state",
                    subject="CacheVault",
                    summary=f"CacheVault state is {cachevault.state}",
                    before=None,
                    after={"state": cachevault.state},
                )
            )
        if cachevault.replacement_required:
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="critical",
                    category="cv_state",
                    subject="CacheVault",
                    summary="CacheVault replacement required",
                    before=None,
                    after={"replacement_required": cachevault.replacement_required},
                )
            )
        if (
            cachevault.capacitance_percent is not None
            and cachevault.capacitance_percent < self.cv_capacitance_warning_percent
        ):
            events.append(
                DetectedEvent(
                    outcome="problem",
                    severity="warning",
                    category="cv_state",
                    subject="CacheVault",
                    summary=(
                        "CacheVault capacitance below "
                        f"{self.cv_capacitance_warning_percent}%: "
                        f"{cachevault.capacitance_percent}%"
                    ),
                    before=None,
                    after={"capacitance_percent": cachevault.capacitance_percent},
                )
            )
        return events


_VD_INFO_STATES = frozenset({"optl", "optimal"})
# Losing RAID redundancy is an actionable data-loss risk, not a routine warning, and
# must reach the default "critical" alert threshold. storcli abbreviates VD states
# (Dgrd, Pdgd, OfLn) with inconsistent casing, so states are compared case-insensitively.
_VD_CRITICAL_STATES = frozenset(
    {"degraded", "dgrd", "partially degraded", "pdgd", "failed", "offline", "offln", "ofln"}
)


def virtual_drive_state_severity(state: str) -> str:
    normalized = normalized_state(state)
    if normalized in _VD_INFO_STATES:
        return "info"
    if normalized in _VD_CRITICAL_STATES:
        return "critical"
    return "warning"


def _new_virtual_drive_event(virtual_drive: VirtualDrive) -> DetectedEvent | None:
    severity = virtual_drive_state_severity(virtual_drive.state)
    if severity == "info":
        return None
    return DetectedEvent(
        outcome="problem",
        severity=severity,
        category="vd_state",
        subject=f"VD {virtual_drive.vd_id}",
        summary=f"VD {virtual_drive.vd_id} state is {virtual_drive.state}",
        before=None,
        after={"state": virtual_drive.state},
    )


def _roc_temperature_event(
    *,
    severity: str,
    summary: str,
    previous_temperature: int | None,
    current_temperature: int,
) -> DetectedEvent:
    return DetectedEvent(
        outcome="resolved" if severity == "info" else "problem",
        severity=severity,
        category="controller_temperature",
        subject="Controller",
        summary=summary,
        before={"roc_temperature_celsius": previous_temperature},
        after={"roc_temperature_celsius": current_temperature},
    )


def _physical_drive_state_event(
    previous: PhysicalDriveSnapshot,
    current: PhysicalDrive,
) -> DetectedEvent:
    severity = physical_drive_state_severity(previous.state, current.state)
    recovered = normalized_state(current.state) in {"online", "onln"} and normalized_state(
        previous.state
    ) in {"failed", "missing", "offline", "ubad", "ugood", "jbod", "rbld", "rebuild"}
    return DetectedEvent(
        outcome="resolved" if recovered else ("change" if severity == "info" else "problem"),
        severity=severity,
        category="pd_state",
        subject=_physical_drive_subject(current),
        summary=(
            f"{_physical_drive_subject(current)} state changed from "
            f"{previous.state} to {current.state}"
        ),
        before={"state": previous.state},
        after={"state": current.state},
    )


def _new_physical_drive_events(current: PhysicalDrive) -> list[DetectedEvent]:
    events: list[DetectedEvent] = []
    state_severity = physical_drive_state_severity(current.state, current.state)
    if state_severity != "info":
        events.append(
            DetectedEvent(
                outcome="problem",
                severity=state_severity,
                category="pd_state",
                subject=_physical_drive_subject(current),
                summary=f"{_physical_drive_subject(current)} state is {current.state}",
                before=None,
                after={"state": current.state},
            )
        )
    events.extend(_new_counter_events(current))
    if current.smart_alert:
        events.append(_smart_alert_event(None, current))
    return events


def _new_counter_events(current: PhysicalDrive) -> list[DetectedEvent]:
    events: list[DetectedEvent] = []
    for field_name, severity, category, label in (
        ("media_errors", "critical", "media_errors", "Media error count"),
        ("other_errors", "warning", "other_errors", "Other error count"),
        (
            "predictive_failures",
            "critical",
            "predictive_failures",
            "Predictive failure count",
        ),
    ):
        after_value = getattr(current, field_name)
        if after_value <= 0:
            continue
        events.append(
            DetectedEvent(
                outcome="problem",
                severity=severity,
                category=category,
                subject=_physical_drive_subject(current),
                summary=f"{label} is {after_value}",
                before=None,
                after={field_name: after_value},
            )
        )
    return events


def _smart_alert_event(
    previous_smart_alert: bool | None,
    current: PhysicalDrive,
) -> DetectedEvent:
    before = None if previous_smart_alert is None else {"smart_alert": previous_smart_alert}
    return DetectedEvent(
        outcome="problem",
        severity="critical",
        category="smart_alert",
        subject=_physical_drive_subject(current),
        summary="SMART alert flagged by drive",
        before=before,
        after={"smart_alert": current.smart_alert},
    )


def physical_drive_state_severity(previous_state: str, current_state: str) -> str:
    normalized = normalized_state(current_state)
    if normalized in {"failed", "missing", "offline", "ubad"}:
        return "critical"
    if normalized in {"jbod", "ugood"}:
        return "warning"
    return "info"


_virtual_drive_state_severity = virtual_drive_state_severity
_physical_drive_state_severity = physical_drive_state_severity


def _cachevault_state_severity(state: str) -> str:
    if normalized_state(state) == "optimal":
        return "info"
    return "critical"


def _counter_events(
    previous: PhysicalDriveSnapshot,
    current: PhysicalDrive,
) -> list[DetectedEvent]:
    events: list[DetectedEvent] = []
    for field_name, severity, category, label in (
        ("media_errors", "critical", "media_errors", "Media error count"),
        ("other_errors", "warning", "other_errors", "Other error count"),
        (
            "predictive_failures",
            "critical",
            "predictive_failures",
            "Predictive failure count",
        ),
    ):
        before_value = getattr(previous, field_name)
        after_value = getattr(current, field_name)
        if before_value >= after_value:
            continue
        events.append(
            DetectedEvent(
                outcome="problem",
                severity=severity,
                category=category,
                subject=_physical_drive_subject(current),
                summary=f"{label} increased from {before_value} to {after_value}",
                before={field_name: before_value},
                after={field_name: after_value},
            )
        )
    return events


def _temperature_event(
    drive: PhysicalDrive,
    *,
    severity: str,
    summary: str,
    before_state: str,
    after_state: str,
) -> DetectedEvent:
    return DetectedEvent(
        outcome="resolved" if severity == "info" else "problem",
        severity=severity,
        category="temperature",
        subject=_physical_drive_subject(drive),
        summary=summary,
        before={
            "state": before_state,
            "temperature_celsius": drive.temperature_celsius,
        },
        after={
            "state": after_state,
            "temperature_celsius": drive.temperature_celsius,
        },
    )


def _physical_drive_subject(drive: PhysicalDrive | PhysicalDriveSnapshot) -> str:
    return f"PD e{drive.enclosure_id}:s{drive.slot_id}"


def _drive_key(drive: PhysicalDrive) -> DriveKey:
    return drive.enclosure_id, drive.slot_id, drive.serial_number


def _presence_event(
    *,
    category: str,
    subject: str,
    present: bool,
    state: str,
    previous_state: str | None = None,
    serial: str | None = None,
) -> DetectedEvent:
    after: dict[str, Any] = {"present": present, "state": state}
    if serial is not None:
        after["serial_number"] = serial
    return DetectedEvent(
        outcome="change" if present else "problem",
        severity="info" if present else "critical",
        category=category,
        subject=subject,
        summary=f"{subject} {'detected' if present else 'no longer detected'}",
        before={"present": not present, "state": previous_state},
        after=after,
    )
