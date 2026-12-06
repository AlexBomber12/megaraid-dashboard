from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from megaraid_dashboard.app import create_app
from megaraid_dashboard.config import get_settings
from megaraid_dashboard.db.dao import insert_snapshot, record_event
from megaraid_dashboard.storcli import StorcliSnapshot
from tests.conftest import TEST_ADMIN_PASSWORD_HASH, TEST_AUTH_HEADER


@dataclass(frozen=True)
class _InsertedEvent:
    id: int
    occurred_at: datetime


@pytest.fixture(autouse=True)
def app_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    env = {
        "ALERT_SMTP_HOST": "smtp.example.test",
        "ALERT_SMTP_PORT": "587",
        "ALERT_SMTP_USER": "alert@example.test",
        "ALERT_SMTP_PASSWORD": "test-token",
        "ALERT_FROM": "alert@example.test",
        "ALERT_TO": "ops@example.test",
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD_HASH": TEST_ADMIN_PASSWORD_HASH,
        "STORCLI_PATH": "/usr/local/sbin/storcli64",
        "METRICS_INTERVAL_SECONDS": "300",
        "COLLECTOR_ENABLED": "false",
        "COLLECTOR_LOCK_PATH": str(tmp_path / "collector.lock"),
        "METRICS_LOCK_PATH": str(tmp_path / "metrics.lock"),
        "DATABASE_URL": "sqlite:///:memory:",
        "LOG_LEVEL": "INFO",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_events_empty_database_renders_empty_state_without_load_more() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        response = client.get("/events")
        partial_response = client.get("/partials/events")

    assert response.status_code == 200
    assert "Waiting for first metrics collection" in response.text
    assert "No events recorded yet." in response.text
    assert 'class="button" hidden>Load Older Events' in response.text
    assert 'id="events-data"' in response.text
    assert 'id="events-pagination"' in response.text
    assert "events-feed.js" in response.text
    assert partial_response.status_code == 200
    assert "Waiting for first metrics collection" in partial_response.text
    assert "No events recorded yet." in partial_response.text


def test_events_route_requires_authentication() -> None:
    test_app = create_app()
    with TestClient(test_app) as client:
        response = client.get("/events")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == 'Basic realm="megaraid-dashboard"'


@pytest.mark.parametrize(
    ("count", "expected_subject", "expect_load_more"),
    [(51, "event-50", True), (50, "event-49", False)],
)
def test_events_page_renders_timeline_and_load_more_state(
    count: int,
    expected_subject: str,
    expect_load_more: bool,
) -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_events(test_app, count=count)

        headers = {"X-Forwarded-Prefix": "/raid"} if expect_load_more else {}
        response = client.get("/events", headers=headers)

    assert response.status_code == 200
    assert 'aria-label="Events timeline"' in response.text
    assert 'id="events-list"' in response.text
    assert "<thead>" not in response.text
    assert "drive-table" not in response.text
    assert f">{expected_subject}<" in response.text
    assert ('class="button" hidden>Load Older Events' not in response.text) is expect_load_more
    assert response.text.count('id="events-pagination"') == 1
    assert "data-poll-url" in response.text
    assert "events-feed.js" in response.text
    if expect_load_more:
        assert "/partials/events" in response.text
        assert "before_occurred_at=" in response.text
        assert response.text.count('id="events-load-more"') == 1


def test_events_page_links_event_detector_slot_tokens_with_forwarded_prefix() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_event(
            test_app,
            occurred_at=datetime(2026, 4, 25, 12, 0, tzinfo=UTC),
            subject="PD e252:s4",
            summary="PD e252:s4 state is Failed",
        )

        response = client.get("/events", headers={"X-Forwarded-Prefix": "/raid"})

    assert response.status_code == 200
    assert 'PD <a href="/raid/drives/252:4">e252:s4</a> state is Failed' in response.text


def test_events_partial_without_cursor_returns_auto_refresh_fragment() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_events(test_app, count=51)
        response = client.get("/partials/events")

    assert response.status_code == 200
    assert response.text.lstrip().startswith("<div")
    assert 'id="events-data"' in response.text
    assert ">event-50<" in response.text
    assert "Load Older Events" in response.text
    assert 'id="events-pagination"' in response.text
    assert 'hx-swap-oob="true"' in response.text
    assert "/partials/events" in response.text
    assert "since=51" in response.text
    assert 'hx-trigger="every 30s"' in response.text
    assert 'hx-swap="none"' in response.text
    assert "<!doctype html>" not in response.text
    assert "site-header" not in response.text


@pytest.mark.parametrize("path", ["/events", "/partials/events"])
def test_events_title_omits_controller_snapshot(
    path: str,
    sample_snapshot: StorcliSnapshot,
) -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_snapshot(test_app, sample_snapshot)
        _insert_app_events(test_app, count=1)
        response = client.get(path)

    assert response.status_code == 200
    assert re.search(r'<section class="page-title">\s*<h1>Events</h1>\s*</section>', response.text)
    assert 'aria-label="Event source"' in response.text
    assert "data-local-time hidden" in response.text
    assert "Waiting for first metrics collection" not in response.text


def test_events_partial_with_valid_cursor_returns_load_more_fragment() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        inserted = _insert_app_events(test_app, count=102)
        cursor_event = inserted[51]

        response = client.get(
            "/partials/events",
            params={
                "before_occurred_at": cursor_event.occurred_at.isoformat(),
                "before_id": str(cursor_event.id),
            },
        )

    assert response.status_code == 200
    assert 'id="events-data"' not in response.text
    assert "<thead>" not in response.text
    assert "<li" in response.text
    assert "<!doctype html>" not in response.text
    # Subjects are rendered as element text; ids like id="event-51" are DB ids.
    assert ">event-50<" in response.text
    assert ">event-51<" not in response.text
    assert 'id="events-pagination" class="events-pagination" hx-swap-oob="true"' in response.text
    assert 'hx-target="#events-list"' in response.text
    assert 'hx-swap="beforeend"' in response.text


def test_events_category_filter_is_preserved_across_partial_requests() -> None:
    test_app = create_app()
    base_time = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        cachevault_events = tuple(
            _insert_app_event(
                test_app,
                occurred_at=base_time + timedelta(minutes=index),
                category="cv_state",
                subject=f"cachevault-{index}",
            )
            for index in range(52)
        )
        _insert_app_event(
            test_app,
            occurred_at=base_time + timedelta(minutes=1, seconds=30),
            category="pd_state",
            subject="physical-drive-leak",
        )

        initial_page_response = client.get("/events", params={"category": "cv_state"})
        refresh_response = client.get("/partials/events", params={"category": "cv_state"})
        cursor_event = cachevault_events[2]
        pagination_response = client.get(
            "/partials/events",
            params={
                "before_occurred_at": cursor_event.occurred_at.isoformat(),
                "before_id": str(cursor_event.id),
                "category": "cv_state",
            },
        )

    assert initial_page_response.status_code == 200
    assert refresh_response.status_code == 200
    assert pagination_response.status_code == 200
    assert "category=cv_state" in initial_page_response.text
    assert "data-poll-url" in initial_page_response.text
    assert "category=cv_state" in refresh_response.text
    assert "since=" in refresh_response.text
    assert "cachevault-51" in refresh_response.text
    assert "physical-drive-leak" not in refresh_response.text
    assert "cachevault-1" in pagination_response.text
    assert "physical-drive-leak" not in pagination_response.text


def test_events_filters_by_severity_and_category() -> None:
    test_app = create_app()
    occurred_at = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_event(
            test_app,
            occurred_at=occurred_at,
            severity="critical",
            category="pd_state",
            subject="matching-critical-pd",
        )
        _insert_app_event(
            test_app,
            occurred_at=occurred_at + timedelta(minutes=1),
            severity="warning",
            category="pd_state",
            subject="wrong-severity",
        )
        _insert_app_event(
            test_app,
            occurred_at=occurred_at + timedelta(minutes=2),
            severity="critical",
            category="temperature",
            subject="wrong-category",
        )

        response = client.get(
            "/events",
            params={"severity": "critical", "category": "pd_state"},
        )

    assert response.status_code == 200
    assert "matching-critical-pd" in response.text
    assert "wrong-severity" not in response.text
    assert "wrong-category" not in response.text


def test_events_filter_chips_reflect_active_state() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        response = client.get("/events", params={"severity": "critical", "category": "pd_state"})

    assert response.status_code == 200
    assert 'class="filter-chip filter-chip--active"' in response.text
    assert 'href="/events?category=pd_state"' in response.text
    assert 'href="/events?severity=critical"' in response.text


def test_events_category_filter_chips_use_persisted_category_keys() -> None:
    test_app = create_app()
    expected_categories = (
        "controller",
        "controller_alarm_setting_changed",
        "pd_state",
        "vd_state",
        "cv_state",
        "smart_alert",
        "media_errors",
        "other_errors",
        "predictive_failures",
        "temperature",
        "controller_temperature",
        "disk_space",
        "system",
        "operator_action",
    )

    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        empty = client.get("/events")
        for index, category in enumerate((*expected_categories, "pd")):
            _insert_app_event(
                test_app,
                occurred_at=datetime(2026, 4, 25, 12, index, tzinfo=UTC),
                category=category,
            )
        response = client.get("/events")
        selected = client.get("/events?category=foreign_config_detected")

    # Chips appear only for categories that have events; query values stay stored keys.
    assert 'class="filter-chips__label">Category<' not in empty.text
    assert response.status_code == 200
    for category in expected_categories:
        assert f'href="/events?category={category}"' in response.text
    for legacy_category in ("vd", "pd", "cachevault", "physical_drive"):
        assert f'href="/events?category={legacy_category}"' not in response.text
    assert ">Drive State <" in response.text
    assert "controller_alarm_setting_changed</" not in response.text
    # A selected category stays offered even without events, so it can be cleared.
    assert ">Foreign Configuration</a>" in selected.text
    assert "filter-chip--active" in selected.text


def test_events_since_poll_returns_oob_newer_events_only() -> None:
    test_app = create_app()
    base_time = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        first = _insert_app_event(test_app, occurred_at=base_time, subject="old-event")
        _insert_app_event(
            test_app,
            occurred_at=base_time + timedelta(minutes=1),
            subject="new-event",
        )

        response = client.get(
            "/events", params={"since": str(first.id)}, headers={"HX-Request": "true"}
        )

    assert response.status_code == 200
    assert 'hx-swap-oob="afterbegin:#events-list"' in response.text
    assert "new-event" in response.text
    assert "old-event" not in response.text
    assert 'id="events-poller"' in response.text


def test_events_since_poll_refreshes_filters_for_a_new_category() -> None:
    test_app = create_app()
    base_time = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        first = _insert_app_event(test_app, occurred_at=base_time, category="pd_state")
        revision = _filter_revision(client.get("/events").text)
        quiet = client.get(
            "/events",
            params={"since": str(first.id), "filters_revision": revision},
            headers={"HX-Request": "true"},
        )
        _insert_app_event(
            test_app, occurred_at=base_time + timedelta(minutes=1), category="smart_alert"
        )
        _insert_app_event(
            test_app, occurred_at=base_time + timedelta(minutes=2), category="pd_state"
        )
        polled = client.get(
            "/events", params={"since": str(first.id)}, headers={"HX-Request": "true"}
        )

    # Nothing new: the filters stay as rendered.
    assert 'id="events-filters"' not in quiet.text
    # New events: the filters are replaced so the new category and counts are current.
    assert '<nav id="events-filters" class="filter-chips"' in polled.text
    assert 'data-filter-state hx-swap-oob="outerHTML"' in polled.text
    assert 'href="/events?category=smart_alert"' in polled.text
    assert '>SMART Alert <span class="filter-chip__count">1</span></a>' in polled.text
    assert '>Drive State <span class="filter-chip__count">2</span></a>' in polled.text


def _filter_revision(html: str) -> str:
    match = re.search(r"filters_revision=([0-9a-f]{64})", html)
    assert match is not None
    return match[1]


@pytest.mark.parametrize("path", ["/events", "/partials/events"])
@pytest.mark.parametrize(
    ("filters", "incoming_category"),
    [
        ({"category": "pd_state"}, "smart_alert"),
        ({"severity": "warning"}, "smart_alert"),
        ({"category": "pd_state", "severity": "warning"}, "pd_state"),
        ({"category": "temperature"}, "smart_alert"),
    ],
)
def test_filtered_poll_refreshes_global_counts_without_consuming_hidden_events(
    path: str, filters: dict[str, str], incoming_category: str
) -> None:
    app = create_app()
    now = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    with TestClient(app, headers=TEST_AUTH_HEADER) as client:
        first = _insert_app_event(app, occurred_at=now, category="pd_state", severity="warning")
        revision = _filter_revision(client.get("/events", params=filters).text)
        _insert_app_event(
            app,
            occurred_at=now + timedelta(seconds=1),
            category=incoming_category,
            severity="critical",
            subject="excluded-event",
        )
        params = {**filters, "since": str(first.id), "filters_revision": revision}
        polled = client.get(path, params=params, headers={"HX-Request": "true"})
        next_revision = _filter_revision(polled.text)
        quiet = client.get(
            path,
            params={**params, "filters_revision": next_revision},
            headers={"HX-Request": "true"},
        )

    assert 'id="events-filters"' in polled.text
    assert 'data-filter-state hx-swap-oob="outerHTML"' in polled.text
    assert "excluded-event" not in polled.text
    assert next_revision != revision
    assert f"since={first.id}&" in polled.text
    assert 'id="events-filters"' not in quiet.text
    if incoming_category == "smart_alert":
        assert '>SMART Alert <span class="filter-chip__count">1</span></a>' in polled.text
    else:
        assert '>Drive State <span class="filter-chip__count">2</span></a>' in polled.text


def test_events_since_poll_replaces_empty_state_when_first_events_arrive() -> None:
    test_app = create_app()
    base_time = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_event(test_app, occurred_at=base_time, subject="first-event")

        response = client.get("/events", params={"since": "0"}, headers={"HX-Request": "true"})

    assert response.status_code == 200
    assert '<div\n    id="events-data"' in response.text
    assert 'hx-swap-oob="outerHTML"' in response.text
    assert 'id="events-list"' in response.text
    assert "first-event" in response.text
    assert 'hx-swap-oob="afterbegin:#events-list"' not in response.text
    assert 'id="events-poller"' in response.text
    assert 'hx-swap-oob="true"' in response.text


def test_events_since_poll_preserves_since_when_no_new_events() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        response = client.get(
            "/events",
            params={"since": "42"},
            headers={"HX-Request": "true"},
        )

    assert response.status_code == 200
    assert 'hx-swap-oob="afterbegin:#events-list"' in response.text
    assert "since=42" in response.text


@pytest.mark.parametrize(
    ("params", "expected_detail"),
    [
        (
            {"before_occurred_at": datetime(2026, 4, 25, 12, 0, tzinfo=UTC).isoformat()},
            "before_occurred_at and before_id must be provided together",
        ),
        ({"before_id": "1"}, "before_occurred_at and before_id must be provided together"),
        (
            {"before_occurred_at": "2026-04-25T12:00:00", "before_id": "1"},
            "before_occurred_at must include a timezone",
        ),
    ],
)
def test_events_partial_rejects_invalid_cursors(
    params: dict[str, str],
    expected_detail: str,
) -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        response = client.get("/partials/events", params=params)

    assert response.status_code == 400
    assert response.json()["detail"] == expected_detail


def test_events_page_formats_time_and_severity_badges() -> None:
    test_app = create_app()
    with TestClient(test_app, headers=TEST_AUTH_HEADER) as client:
        occurred_at = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
        for index, severity in enumerate(("info", "warning", "critical", "other")):
            _insert_app_event(
                test_app,
                occurred_at=occurred_at + timedelta(minutes=index),
                severity=severity,
                subject=f"severity-{severity}",
            )

        response = client.get("/events")

    assert response.status_code == 200
    assert 'datetime="2026-04-25T12:00:00Z" data-local-time hidden' in response.text
    assert "<noscript>2026-04-25T12:00:00Z UTC</noscript>" in response.text
    assert "2026-04-25T12:00:00Z UTC" in response.text
    # Event importance is an icon and a word; Info is never the Healthy green.
    assert "event-severity--info" in response.text
    assert "event-severity--warning" in response.text
    assert "event-severity--critical" in response.text
    assert "event-severity--unknown" in response.text
    assert "status-badge--optimal" not in response.text
    assert "Info" in response.text
    assert "Warning" in response.text
    assert "Critical" in response.text
    assert "Unknown" in response.text


def _insert_app_events(test_app: FastAPI, *, count: int) -> tuple[_InsertedEvent, ...]:
    base_time = datetime(2026, 4, 25, 12, 0, tzinfo=UTC)
    return tuple(
        _insert_app_event(
            test_app,
            occurred_at=base_time + timedelta(minutes=index),
            subject=f"event-{index}",
        )
        for index in range(count)
    )


def _insert_app_snapshot(test_app: FastAPI, sample_snapshot: StorcliSnapshot) -> None:
    session_factory = cast(sessionmaker[Session], test_app.state.session_factory)
    with session_factory() as session:
        insert_snapshot(session, sample_snapshot)
        session.commit()


def _insert_app_event(
    test_app: FastAPI,
    *,
    occurred_at: datetime,
    severity: str = "info",
    category: str = "pd_state",
    subject: str = "event",
    summary: str = "Drive state changed",
) -> _InsertedEvent:
    session_factory = cast(sessionmaker[Session], test_app.state.session_factory)
    with session_factory() as session:
        event = record_event(
            session,
            severity=severity,
            category=category,
            subject=subject,
            summary=summary,
        )
        event.occurred_at = occurred_at
        session.commit()
        return _InsertedEvent(id=event.id, occurred_at=event.occurred_at)


def test_controller_log_authentication_reads_and_errors() -> None:
    from unittest.mock import patch

    from megaraid_dashboard.storcli import StorcliError
    from megaraid_dashboard.storcli.event_log import ControllerEvent

    row = ControllerEvent(sequence="0x09", time="09:10", code="0x12", description="<test>")
    with (
        patch(
            "megaraid_dashboard.services.controller_log.ControllerLogReader.read",
            side_effect=[[row], [], StorcliError("Read failed")],
        ) as read,
        TestClient(create_app()) as client,
    ):
        assert client.get("/partials/controller-log").status_code == 401
        result = client.get("/events/controller", headers=TEST_AUTH_HEADER)
        assert result.url.params["source"] == "controller"
        assert result.status_code == 200
        read.assert_not_called()
        result = client.get("/partials/controller-log", headers=TEST_AUTH_HEADER)
        assert result.json() == [
            {
                **row.model_dump(exclude={"locale", "device_key"}),
                "level": "unknown",
                "category_label": "Controller Log",
                "occurred_at": None,
            }
        ]
        assert result.headers["cache-control"] == "no-store"
        assert client.get("/partials/controller-log", headers=TEST_AUTH_HEADER).json() == []
        failure = client.get("/partials/controller-log", headers=TEST_AUTH_HEADER)
        assert failure.status_code == 503
        assert failure.json() == {"error": "Read failed"}


def test_feed_poll_drains_bursts_in_id_order_and_preserves_source() -> None:
    app = create_app()
    with TestClient(app, headers=TEST_AUTH_HEADER) as client:
        _insert_app_events(app, count=53)
        page = client.get("/events?source=dashboard")
        assert "source=dashboard" in page.text
        assert 'data-source="dashboard"' in page.text
        first = client.get("/partials/events?since=0&feed=1&source=dashboard")
        ids = re.findall(r'data-event-id="(\d+)"', first.text)
        assert ids == [str(i) for i in range(1, 51)]
        assert "since=50" in first.text
        second = client.get("/partials/events?since=50&feed=1&source=dashboard")
        assert re.findall(r'data-event-id="(\d+)"', second.text) == ["51", "52", "53"]


def test_controller_filters_and_flags_survive_severity_links() -> None:
    with TestClient(create_app(), headers=TEST_AUTH_HEADER) as client:
        result = client.get("/events?source=controller&progress=1&undated=1")
        assert result.status_code == 200
        assert (
            'href="/events?severity=warning&amp;source=controller&amp;progress=1&amp;undated=1"'
            in result.text
        )


async def test_controller_feed_and_collector_share_one_read(
    monkeypatch: pytest.MonkeyPatch, sample_snapshot: StorcliSnapshot
) -> None:
    import asyncio
    import threading
    from unittest.mock import AsyncMock, Mock

    from megaraid_dashboard.db.dao import get_state
    from megaraid_dashboard.storcli import StorcliError
    from tests.test_services.test_firmware_alerts import row
    from tests.test_services.test_scheduler import _service

    app = create_app()
    started = threading.Event()
    release = threading.Event()

    def read(*args: object, **kwargs: object) -> list:
        started.set()
        assert release.wait(5)
        return [row(3)]

    invocation = Mock(side_effect=read)
    monkeypatch.setattr("megaraid_dashboard.services.controller_log.read_event_log", invocation)
    with TestClient(app, headers=TEST_AUTH_HEADER) as client:
        service = _service(app.state.session_factory)
        service.settings = app.state.settings
        service.controller_log = app.state.controller_log_reader
        snapshot = AsyncMock(return_value=(sample_snapshot, {}))
        monkeypatch.setattr(
            "megaraid_dashboard.services.scheduler.collect_storcli_snapshot", snapshot
        )
        route = asyncio.create_task(asyncio.to_thread(client.get, "/partials/controller-log"))
        assert await asyncio.to_thread(started.wait, 5)
        cycle = asyncio.create_task(service.run_once())
        await asyncio.sleep(0)
        snapshot.assert_awaited_once()
        release.set()
        assert (await route).json()[0]["sequence"] == "0x3"
        assert await cycle
        invocation.assert_called_once()
        invocation.side_effect = StorcliError("unavailable")
        monkeypatch.setattr(
            "megaraid_dashboard.services.controller_log.monotonic", lambda: float("inf")
        )
        snapshot.return_value = (
            sample_snapshot.model_copy(
                update={"captured_at": sample_snapshot.captured_at + timedelta(seconds=30)}
            ),
            {},
        )
        assert await service.run_once()
        with app.state.session_factory() as session:
            assert get_state(session, "controller_log_alert_seq") == "3"
