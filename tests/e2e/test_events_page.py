"""Events navigation, legacy bookmarks, quick filters, pagination, and live polling."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Page, expect

from megaraid_dashboard.db import Event, get_engine, get_sessionmaker
from megaraid_dashboard.services.events import category_label


def test_events_page_renders_with_authenticated_user(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
) -> None:
    del snapshot_with_drives
    response = authenticated_page.goto(f"{live_server}/events")
    assert response is not None
    assert response.status == 200, f"expected 200, got {response.status}"
    content = authenticated_page.content().lower()
    assert "event" in content, "events page should render with events table or empty state"


OPERATOR_CATEGORIES = (
    "operator_action",
    "drive_mark_ubad",
    "drive_mark_ugood",
    "drive_spin_down",
    "drive_make_hot_spare",
    "controller_buzzer_silence",
    "controller_buzzer_disable",
    "controller_buzzer_enable",
)


def _add_events(database_url: str, *, start: int, count: int) -> None:
    engine = get_engine(database_url)
    try:
        with get_sessionmaker(engine)() as session, session.begin():
            for index in range(start, start + count):
                session.add(
                    Event(
                        occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index),
                        severity="warning",
                        category=OPERATOR_CATEGORIES[index % len(OPERATOR_CATEGORIES)],
                        subject="Operator action",
                        summary=f"Action {index}: result=failed; controller busy",
                        operator_username="test-operator",
                    )
                )
            session.add(
                Event(
                    occurred_at=datetime(2026, 1, 2, tzinfo=UTC),
                    severity="warning",
                    category="pd_state",
                    subject="drive 252:0",
                    summary="Unrelated drive event",
                )
            )
            session.add(
                Event(
                    occurred_at=datetime(2026, 1, 2, tzinfo=UTC),
                    severity="info",
                    category="operator_action",
                    subject="Operator action",
                    summary="Info action: result=success",
                    operator_username="another-operator",
                )
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize("entry", ["quick_filter", "legacy_bookmark"])
def test_operator_actions_preserve_filters_records_pagination_and_polling(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    entry: str,
) -> None:
    page = authenticated_page
    _add_events(snapshot_with_drives, start=0, count=57)
    page.clock.install()
    if entry == "legacy_bookmark":
        response = page.goto(f"{live_server}/audit")
        assert response is not None
        assert response.request.redirected_from is not None
        assert response.request.redirected_from.url == f"{live_server}/audit"
    else:
        page.goto(f"{live_server}/events")
        page.get_by_role("link", name="Operator Actions", exact=True).click()

    nav = page.get_by_role("navigation", name="Primary navigation")
    expect(nav.get_by_role("link", name="Events", exact=True)).to_have_count(1)
    expect(nav.get_by_role("link", name="Audit", exact=True)).to_have_count(0)
    expect(nav.get_by_role("link", name="Events", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    expect(page).to_have_title("Events - MegaRAID Dashboard")
    expect(page.get_by_role("heading", name="Events", exact=True)).to_be_visible()
    quick_filter = page.get_by_role("link", name="Operator Actions", exact=True)
    expect(quick_filter).to_have_attribute("aria-pressed", "true")
    assert parse_qs(urlsplit(page.url).query) == {"category": list(OPERATOR_CATEGORIES)}
    page.get_by_role("link", name="Warning", exact=True).click()
    filter_url = page.url
    expected_filters = {"category": list(OPERATOR_CATEGORIES), "severity": ["warning"]}
    assert parse_qs(urlsplit(filter_url).query) == expected_filters
    # Category toggles remain usable alongside the preset and severity filter.
    page.get_by_role("link", name=re.compile(r"^Drive State \d+$")).click()
    expect(quick_filter).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#events-list")).to_contain_text("Unrelated drive event")
    quick_filter.click()
    assert page.url == filter_url
    page.reload()
    expect(quick_filter).to_have_attribute("aria-pressed", "true")
    expect(page.locator("[data-event-id]")).to_have_count(50)

    with page.expect_response(lambda r: "before_id=" in r.url) as older:
        page.get_by_role("button", name="Load Older Events").click()
    query = parse_qs(urlsplit(older.value.url).query)
    for key, values in expected_filters.items():
        assert query[key] == values
    expect(page.locator("[data-event-id]")).to_have_count(57)
    expect(page.get_by_role("button", name="Load Older Events")).to_be_hidden()
    for index in range(57):
        row = page.locator("[data-event-id]").filter(has_text=f"Action {index}:")
        expect(row).to_contain_text(f"Action {index}: result=failed; controller busy")
        expect(row.locator(".event-actor")).to_have_text("by test-operator")
        timestamp = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index)
        expect(row.locator("time")).to_have_attribute(
            "datetime", timestamp.isoformat().replace("+00:00", "Z")
        )
    expect(page.locator("#events-list")).not_to_contain_text("Unrelated drive event")
    expect(page.locator("#events-list")).not_to_contain_text("Info action")

    new_category = OPERATOR_CATEGORIES[57 % len(OPERATOR_CATEGORIES)]
    counted_chip = page.locator("#events-filters .filter-chip:has(.filter-chip__count)").filter(
        has_text=category_label(new_category)
    )
    count_before = int(counted_chip.locator(".filter-chip__count").inner_text())
    _add_events(snapshot_with_drives, start=57, count=1)
    # Exercise the 30-second events feed poll without a wall-clock sleep.
    with page.expect_response(lambda r: "/partials/events?" in r.url and "since=" in r.url) as poll:
        page.clock.fast_forward(30_000)
    # The poll also replaces the filters: counts stay current and the preset stays pressed.
    expect(counted_chip.locator(".filter-chip__count")).to_have_text(str(count_before + 1))
    expect(quick_filter).to_have_attribute("aria-pressed", "true")
    query = parse_qs(urlsplit(poll.value.url).query)
    for key, values in expected_filters.items():
        assert query[key] == values
    page.get_by_role("button", name="1 new event", exact=True).click()
    expect(page.locator("[data-event-id]")).to_have_count(58)
    expect(page.locator("#events-list").locator("li").first).to_contain_text("Action 57:")
    expect(page.locator("#events-list")).not_to_contain_text("Unrelated drive event")
    expect(page.locator("#events-list")).not_to_contain_text("Info action")
    assert page.url == filter_url
    expect(page.get_by_role("heading", name="Events", exact=True)).to_be_visible()

    page.get_by_role("link", name="Reset filters", exact=True).click()
    assert page.url == f"{live_server}/events"
    expect(page.get_by_role("link", name="Reset filters", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(quick_filter).to_have_attribute("aria-pressed", "false")
    expect(page.get_by_role("link", name="Warning", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    expect(page.locator("#events-list")).to_contain_text("Unrelated drive event")
    expect(page.locator("#events-list")).to_contain_text("Info action: result=success")
    page.get_by_role("button", name="Load Older Events").click()
    expect(page.locator("[data-event-id]")).to_have_count(62)


def test_empty_operator_filter_poll_keeps_events_title_and_reset(
    authenticated_page: Page, live_server: str, snapshot_with_drives: str
) -> None:
    page = authenticated_page
    page.clock.install()
    page.goto(f"{live_server}/audit")
    expect(page.get_by_role("heading", name="No events recorded yet.")).to_be_visible()
    filter_url = page.url
    _add_events(snapshot_with_drives, start=0, count=1)
    with page.expect_response(lambda r: "since=0" in r.url):
        page.clock.fast_forward(30_000)
    expect(page.locator("[data-event-id]")).to_have_count(2)
    expect(page.get_by_role("heading", name="Events", exact=True)).to_be_visible()
    expect(page).to_have_title("Events - MegaRAID Dashboard")
    expect(page.get_by_role("link", name="Operator Actions", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.locator("#events-list")).not_to_contain_text("Unrelated drive event")
    assert page.url == filter_url
    page.get_by_role("link", name="Reset filters", exact=True).click()
    expect(page.locator("[data-event-id]")).to_have_count(3)
    expect(page.locator("#events-list")).to_contain_text("Unrelated drive event")


def test_one_feed_loads_one_batch_per_click_and_keeps_history(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from megaraid_dashboard.storcli.event_log import ControllerEvent
    from megaraid_dashboard.storcli.exceptions import StorcliError

    records = [
        ControllerEvent(
            sequence=str(i), time="120 s after controller reboot", code="42", description="Repeated"
        )
        for i in range(120, 0, -1)
    ]
    read = Mock(return_value=records)
    monkeypatch.setattr("megaraid_dashboard.services.controller_log.ControllerLogReader.read", read)
    _add_events(snapshot_with_drives, start=0, count=61)
    page = authenticated_page
    page.clock.install()
    page.goto(f"{live_server}/events")
    feed = page.locator("#events-list")
    items = feed.locator("li")
    older = page.get_by_role("button", name="Load Older Events")
    expect(
        page.get_by_role("navigation", name="Event source").get_by_role(
            "link", name="All", exact=True
        )
    ).to_have_attribute("aria-current", "page")
    expect(items).to_have_count(50)
    first = items.all_text_contents()
    older.click()
    expect(items).to_have_count(100)
    assert items.all_text_contents()[:50] == first
    older.click()
    expect(items).to_have_count(150)
    assert read.call_count == 1
    expect(feed.locator("[data-sequence]")).to_have_count(87)
    read.side_effect = StorcliError("Temporary read failure")
    with page.expect_response(lambda r: "/partials/controller-log" in r.url and r.status == 503):
        page.clock.fast_forward(30_000)
    expect(page.get_by_text("Controller log unavailable. Retrying.")).to_be_visible()
    expect(items).to_have_count(150)
    expect(older).to_be_enabled()
    read.side_effect = None
    records.insert(0, records[0].model_copy(update={"sequence": "121"}))
    _add_events(snapshot_with_drives, start=62, count=1)
    page.clock.fast_forward(30_000)
    new = page.get_by_role("button", name="4 new events")
    expect(new).to_be_visible()
    expect(items).to_have_count(150)
    new.click()
    expect(items).to_have_count(154)
    older.click()
    expect(items).to_have_count(187)
    expect(older).to_be_hidden()
    assert (
        len(
            set(
                feed.locator("[data-sequence]").evaluate_all(
                    "(nodes) => nodes.map(n => n.dataset.sequence)"
                )
            )
        )
        == 121
    )
    source = page.get_by_role("navigation", name="Event source")
    source.get_by_role("link", name="Controller").click()
    expect(items).to_have_count(50)
    expect(feed.locator("[data-event-id]")).to_have_count(0)
    older.click()
    expect(items).to_have_count(100)
    source.get_by_role("link", name="Dashboard").click()
    expect(items).to_have_count(50)
    calls = read.call_count
    page.clock.fast_forward(30_000)
    assert read.call_count == calls


def test_all_interleaves_dated_firmware_and_dashboard_rows(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import update

    from megaraid_dashboard.db import ControllerSnapshot
    from megaraid_dashboard.storcli.event_log import ControllerEvent

    _add_events(snapshot_with_drives, start=0, count=120)
    engine = get_engine(snapshot_with_drives)
    with get_sessionmaker(engine)() as session, session.begin():
        session.execute(update(ControllerSnapshot).values(raw_json={"clock_basis": "utc"}))
    engine.dispose()
    records = [
        ControllerEvent(
            sequence=str(i),
            time=(datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i, seconds=30)).strftime(
                "%a %b %d %H:%M:%S %Y"
            ),
            code="42",
            description="Repeated",
        )
        for i in reversed(range(120))
    ]
    monkeypatch.setattr(
        "megaraid_dashboard.services.controller_log.ControllerLogReader.read",
        lambda *a, **kw: records,
    )
    page = authenticated_page
    page.goto(f"{live_server}/events")
    feed = page.locator("#events-list")
    expect(feed.locator("[data-sequence]")).to_have_count(24)
    expect(feed.locator("li").nth(2)).to_have_attribute("data-sequence", "119")
    expect(feed.locator("li").nth(3)).to_contain_text("Action 119:")
    for expected in [100, 150, 200, 242]:
        page.get_by_role("button", name="Load Older Events").click()
        expect(feed.locator("li")).to_have_count(expected)
    times = feed.locator("time").evaluate_all("(nodes) => nodes.map(n => Date.parse(n.dateTime))")
    assert len(times) == 242
    assert times == sorted(times, reverse=True)


def test_feed_reorders_existing_firmware_after_first_clock_calibration(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import update

    from megaraid_dashboard.db import ControllerSnapshot
    from megaraid_dashboard.storcli.event_log import ControllerEvent

    _add_events(snapshot_with_drives, start=0, count=60)
    records = [
        ControllerEvent(
            sequence="1", time="Sun Dec  6 14:00:35 2026", code="42", description="Firmware"
        )
    ]
    monkeypatch.setattr(
        "megaraid_dashboard.services.controller_log.ControllerLogReader.read",
        lambda *a, **kw: records,
    )
    page = authenticated_page
    page.clock.install()
    page.goto(f"{live_server}/events")
    items = page.locator("#events-list li")
    expect(items).to_have_count(50)
    engine = get_engine(snapshot_with_drives)
    with get_sessionmaker(engine)() as session, session.begin():
        session.execute(update(ControllerSnapshot).values(raw_json={"clock_basis": "utc"}))
    engine.dispose()
    page.clock.fast_forward(30_000)
    expect(items.first).to_have_attribute("data-sequence", "1")
    expect(items.first.locator("time")).to_have_attribute("datetime", "2026-12-06T14:00:35+00:00")
    expect(page.locator("li[data-sequence='1']")).to_have_count(1)


def test_first_controller_recovery_only_announces_firmware(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from megaraid_dashboard.storcli.event_log import ControllerEvent
    from megaraid_dashboard.storcli.exceptions import StorcliError

    read = Mock(side_effect=StorcliError("Unavailable"))
    monkeypatch.setattr("megaraid_dashboard.services.controller_log.ControllerLogReader.read", read)
    _add_events(snapshot_with_drives, start=0, count=150)
    page = authenticated_page
    page.clock.install()
    page.goto(f"{live_server}/events")
    expect(page.get_by_text("Controller log unavailable. Retrying.")).to_be_visible()
    page.get_by_role("button", name="Load Older Events").click()
    expect(page.locator("li[data-event-id]")).to_have_count(100)
    read.side_effect = None
    read.return_value = [
        ControllerEvent(
            sequence="1", time="10 s after controller reboot", code="42", description="Recovered"
        )
    ]
    page.clock.fast_forward(30_000)
    page.get_by_role("button", name="1 new event", exact=True).click()
    expect(page.locator("li[data-sequence]")).to_have_text(re.compile("Recovered"))
    expect(page.locator("li[data-event-id]")).to_have_count(100)


def test_unified_event_levels(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    from pathlib import Path

    from megaraid_dashboard.storcli.event_log import ControllerEvent

    samples = [
        (4, "Controller requires attention"),
        (1, "Drive command timeout"),
        (0, "Driver loaded"),
        (-1, "Patrol read progress"),
        (-2, "Debug detail"),
        (None, "Unclassified event"),
    ]
    records = [
        ControllerEvent(
            sequence=hex(200 - i),
            time="12 s after controller reboot",
            code="0x10",
            description=message,
            event_class=level,
            locale=2,
        )
        for i, (level, message) in enumerate(samples)
    ]
    monkeypatch.setattr(
        "megaraid_dashboard.services.controller_log.ControllerLogReader.read",
        lambda *a, **kw: records,
    )
    engine = get_engine(snapshot_with_drives)
    with get_sessionmaker(engine)() as session, session.begin():
        for category, outcome, message in [
            ("temperature", "resolved", "Drive temperature back to normal"),
            ("operator_action", "change", "Controller alarm silenced"),
            ("system", "change", "Collection started"),
        ]:
            session.add(
                Event(
                    occurred_at=datetime.now(UTC),
                    severity="info",
                    category=category,
                    subject="Controller",
                    summary=message,
                    outcome=outcome,
                )
            )
    engine.dispose()
    page = authenticated_page
    page.goto(live_server + "/events")
    items = page.locator("#events-list")
    expect(items.locator("li")).to_have_count(7)
    for level, token in [
        ("resolved", "optimal"),
        ("operator", "accent"),
        ("critical", "critical"),
        ("warning", "warning"),
    ]:
        row = items.locator(".events-timeline__item--" + level).first
        assert row.evaluate(
            """(n, token) => {
                const s = getComputedStyle(n);
                const p = document.createElement('span');
                n.append(p);
                p.style.color = 'var(--color-'+token+')';
                const valid = s.borderLeftWidth === '3px' &&
                              s.borderLeftColor === getComputedStyle(p).color;
                p.remove();
                return valid;
            }""",
            token,
        )
    info = items.locator(".event-severity--info svg").first
    assert info.evaluate(
        """n => {
            const e = document.createElement('span');
            document.body.append(e);
            e.style.color = 'var(--color-muted)';
            const same = getComputedStyle(e).color === getComputedStyle(n).color;
            e.remove();
            return same;
        }"""
    )
    expect(items.get_by_text("Debug detail")).to_have_count(0)
    expect(items.get_by_text("Patrol read progress")).to_have_count(0)

    def capture(name: str, selector: str) -> None:
        if directory := os.getenv("UI_SCREENSHOT_DIR"):
            path = Path(directory)
            path.mkdir(parents=True, exist_ok=True)
            page.locator(selector).screenshot(path=str(path / (name + ".png")))

    capture("events-all", "#events-data")
    page.get_by_role("link", name="Show progress").click()
    expect(items.get_by_text("Patrol read progress")).to_be_visible()
    page.get_by_role("link", name="Critical", exact=True).click()
    expect(items.locator("li")).to_have_count(1)
    expect(items.get_by_text("Controller requires attention")).to_be_visible()
    page.locator("[data-undated-link]").click()
    expect(items.locator("li")).to_have_count(1)
    page.goto(live_server + "/events?source=controller")
    expect(items.locator("li")).to_have_count(4)
    capture("events-controller", "#events-data")
    page.goto(live_server + "/events?source=dashboard")
    expect(items.locator("li")).to_have_count(3)
    capture("events-dashboard", "#events-data")
    page.goto(live_server + "/")
    expect(page.locator(".activity-item-v2 .event-severity--resolved")).to_be_visible()
    capture("recent-activity", ".activity-v2")


@pytest.mark.parametrize("empty_read", [True, False])
def test_controller_sequence_reuse_keeps_dashboard(
    authenticated_page: Page,
    live_server: str,
    snapshot_with_drives: str,
    monkeypatch: pytest.MonkeyPatch,
    empty_read: bool,
) -> None:
    from megaraid_dashboard.storcli.event_log import ControllerEvent

    _add_events(snapshot_with_drives, start=0, count=3)
    old = ControllerEvent(
        sequence="1",
        time="10 s after controller reboot",
        code="42",
        event_class=0,
        description="Earlier firmware record",
    )
    records = [old]
    monkeypatch.setattr(
        "megaraid_dashboard.services.controller_log.ControllerLogReader.read",
        lambda *a, **kw: records,
    )
    page = authenticated_page
    page.clock.install()
    page.goto(f"{live_server}/events")
    row = page.locator("li[data-sequence='1']")
    expect(row).to_contain_text("Earlier firmware record")
    dashboard = page.locator("li[data-event-id]")
    original_ids = dashboard.evaluate_all("(nodes) => nodes.map(n => n.dataset.eventId)")
    assert len(original_ids) >= 3
    if empty_read:
        records.clear()
        page.clock.fast_forward(30_000)
        expect(row).to_have_count(0)
        # Firmware can clear its rows while the dashboard request is still in flight.
        # Let both finish before advancing the next interval, or the busy feed skips it.
        expect(page.locator("#events-load-more")).to_be_enabled()
    records[:] = [old.model_copy(update={"description": "New firmware incident", "event_class": 2})]
    page.clock.fast_forward(30_000)
    expect(row).to_contain_text("New firmware incident")
    expect(row).to_have_class(re.compile("item--critical"))
    assert dashboard.evaluate_all("(nodes) => nodes.map(n => n.dataset.eventId)") == original_ids
