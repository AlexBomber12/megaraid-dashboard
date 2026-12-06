"""Presentation of source-native event classifications."""

from __future__ import annotations

OPERATOR_CATEGORIES = {
    "operator_action",
    "drive_mark_ubad",
    "drive_mark_ugood",
    "drive_spin_down",
    "drive_make_hot_spare",
    "controller_buzzer_silence",
    "controller_buzzer_disable",
    "controller_buzzer_enable",
    "controller_alarm_setting_changed",
}
_CLASS_LEVELS = {
    4: "critical",
    3: "critical",
    2: "critical",
    1: "warning",
    0: "info",
    -1: "progress",
    -2: "debug",
}
_LOCALES = {
    1: "Virtual Drive",
    2: "Drive",
    4: "Enclosure",
    8: "CacheVault/BBU",
    16: "SAS",
    32: "Controller",
    64: "Configuration",
    128: "Cluster",
}


def firmware_level(event_class: int | None) -> str:
    return _CLASS_LEVELS.get(event_class, "unknown") if event_class is not None else "unknown"


def firmware_category(locale: int | None) -> str:
    if locale is None or locale & ~0xFF:
        return "Controller Log"
    return _LOCALES.get(locale & -locale, "Controller Log")


def dashboard_level(severity: str, outcome: str | None, category: str, actor: str | None) -> str:
    if severity != "info":
        return severity if severity in {"critical", "warning"} else "unknown"
    if outcome == "resolved":
        return "resolved"
    if outcome is not None and (actor or category in OPERATOR_CATEGORIES):
        return "operator"
    return "info"
