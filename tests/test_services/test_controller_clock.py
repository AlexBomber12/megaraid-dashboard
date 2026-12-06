import os
import time
from datetime import UTC, datetime

import pytest

from megaraid_dashboard.services.controller_clock import clock_basis, controller_event_time


def test_controller_clock_calibration_and_unknown_times(monkeypatch: pytest.MonkeyPatch) -> None:
    previous = os.environ.get("TZ")
    try:
        monkeypatch.setenv("TZ", "Europe/Rome")
        time.tzset()
        now = datetime(2026, 12, 6, 14, tzinfo=UTC)
        assert clock_basis("", now) is None
        assert clock_basis("12/06/2026, 16:00:00", now) is None
        assert clock_basis("12/06/2026, 14:00:02", now) == "utc"
        assert clock_basis("12/06/2026, 15:00:02", now) == "local"
        wall = "Sun Dec  6 15:00:02 2026"
        assert controller_event_time(wall, None) is None
        assert controller_event_time("120 s after controller reboot", "local") is None
        assert controller_event_time(wall, "utc") == "2026-12-06T15:00:02+00:00"
        assert controller_event_time(wall, "local") == "2026-12-06T14:00:02+00:00"
        assert controller_event_time("Sun Oct 25 02:30:00 2026", "local") is None
        assert controller_event_time("Sun Mar 29 02:30:00 2026", "local") is None
        monkeypatch.setenv("TZ", "Europe/London")
        time.tzset()
        assert clock_basis("12/06/2026, 14:00:02", now) == "utc_or_local"
        assert controller_event_time(wall, "utc_or_local") == "2026-12-06T15:00:02+00:00"
        assert controller_event_time("Wed Jul  1 15:00:02 2026", "utc_or_local") is None
    finally:
        if previous is None:
            monkeypatch.delenv("TZ")
        else:
            monkeypatch.setenv("TZ", previous)
        time.tzset()
