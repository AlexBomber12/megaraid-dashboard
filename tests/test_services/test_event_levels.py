import ast
from pathlib import Path

import pytest

from megaraid_dashboard.services.event_levels import (
    OPERATOR_CATEGORIES,
    dashboard_level,
    firmware_category,
    firmware_level,
)


@pytest.mark.parametrize(
    ("value", "level"),
    [
        (-2, "debug"),
        (-1, "progress"),
        (0, "info"),
        (1, "warning"),
        (2, "critical"),
        (3, "critical"),
        (4, "critical"),
        (5, "unknown"),
        (None, "unknown"),
    ],
)
def test_class(value: int | None, level: str) -> None:
    assert firmware_level(value) == level


@pytest.mark.parametrize(
    ("value", "label"),
    [
        (1, "Virtual Drive"),
        (2, "Drive"),
        (4, "Enclosure"),
        (8, "CacheVault/BBU"),
        (16, "SAS"),
        (32, "Controller"),
        (64, "Configuration"),
        (128, "Cluster"),
        (6, "Drive"),
        (0, "Controller Log"),
        (None, "Controller Log"),
        (0xFFFF, "Controller Log"),
        (257, "Controller Log"),
    ],
)
def test_locale(value: int | None, label: str) -> None:
    assert firmware_category(value) == label


@pytest.mark.parametrize("category", sorted(OPERATOR_CATEGORIES))
def test_priority_and_legacy(category: str) -> None:
    assert dashboard_level("info", "change", category, None) == "operator"
    assert dashboard_level("info", "change", "other", "alice") == "operator"
    assert dashboard_level("info", "resolved", category, "alice") == "resolved"
    assert dashboard_level("warning", "resolved", category, None) == "warning"
    assert dashboard_level("critical", "problem", category, "alice") == "critical"
    assert dashboard_level("other", "resolved", category, "alice") == "unknown"
    assert dashboard_level("info", None, category, "alice") == "info"
    assert dashboard_level("info", "change", "other", None) == "info"


def test_application_event_producers_declare_an_outcome() -> None:
    root = Path(__file__).resolve().parents[2] / "src/megaraid_dashboard"
    for path in root.rglob("*.py"):
        for call in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id in {"Event", "DetectedEvent", "record_event"}
            ):
                assert "outcome" in {kw.arg for kw in call.keywords}, (path, call.lineno)
