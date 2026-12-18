"""End-to-end test infrastructure.

Fixtures:

* ``live_server`` (session-scoped): one uvicorn-hosted FastAPI app shared across
  every test in the session. Yields the base URL. Tests that need clean DB state
  reset via ``fresh_db``, not by restarting the server.
* ``fresh_db`` (function-scoped): per-test SQLite database with ``alembic upgrade head``
  applied. Yields the SQLAlchemy URL and rebinds the running ``live_server`` app's
  engine, sessionmaker, and health engine to the fresh DB for the duration of the
  test, restoring the originals on teardown. This is what makes the session-scoped
  server safe to share across tests that write data.
* ``test_admin_creds`` (function-scoped): admin credentials plus an env file for
  tests that need to drive auth flows. The credentials are stable across the
  session so they also match what ``live_server`` was started with.
* ``authenticated_page`` (function-scoped): Playwright ``Page`` bound to a fresh
  browser context with valid admin ``http_credentials`` pre-set, ready to drive
  authenticated UI flows.
"""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import bcrypt
import pytest
import uvicorn
from fastapi import FastAPI
from playwright.sync_api import Browser, Page, expect
from sqlalchemy.engine import Engine

from tests.safety.harness import FakeStorcli

E2E_ADMIN_USERNAME = "e2e-admin"
E2E_ADMIN_PASSWORD = "e2e-test-pass-1234"
E2E_ADMIN_PASSWORD_HASH = bcrypt.hashpw(
    E2E_ADMIN_PASSWORD.encode(),
    bcrypt.gensalt(rounds=4),
).decode()

_SERVER_STARTUP_POLL_INTERVAL_SECONDS = 0.1
_SERVER_STARTUP_TIMEOUT_SECONDS = 10.0
_SERVER_SHUTDOWN_TIMEOUT_SECONDS = 10.0
_HEALTH_CHECK_SQLITE_BUSY_TIMEOUT_MS = 250
_STORCLI_STUB_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "printf '%s\\n' "
    '\'{"Controllers": [{"Command Status": {"Status": "Success"}, "Response Data": {}}]}\'\n'
    "exit 0\n"
)
_STORCLI_STUB_MODE = 0o755


def _free_port() -> int:
    with contextlib.closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_storcli_stub(path: Path) -> Path:
    path.write_text(_STORCLI_STUB_SCRIPT, encoding="utf-8")
    path.chmod(_STORCLI_STUB_MODE)
    return path


def _alembic_upgrade(database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    project_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(project_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(project_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


def _build_env(
    *,
    database_url: str,
    storcli_path: str,
    admin_password_hash: str,
) -> dict[str, str]:
    return {
        "ADMIN_USERNAME": E2E_ADMIN_USERNAME,
        "ADMIN_PASSWORD_HASH": admin_password_hash,
        "DATABASE_URL": database_url,
        "STORCLI_PATH": storcli_path,
        "STORCLI_USE_SUDO": "false",
        "ALERT_SMTP_HOST": "smtp.invalid",
        "ALERT_SMTP_PORT": "587",
        "ALERT_SMTP_USER": "test",
        "ALERT_SMTP_PASSWORD": "test",
        "ALERT_FROM": "alerts@example.com",
        "ALERT_TO": "ops@example.com",
        "ALERT_SMTP_USE_STARTTLS": "false",
        "METRICS_INTERVAL_SECONDS": "300",
        "LOG_LEVEL": "WARNING",
        "COLLECTOR_ENABLED": "false",
        "TELEGRAM_ENABLED": "false",
        "MAINTENANCE_MODE": "false",
        "DESTRUCTIVE_MODE": "false",
        "METRICS_ENABLED": "false",
        "AUTH_RATE_LIMIT_PER_MINUTE": "5",
        "AUTH_RATE_LIMIT_BURST": "0",
    }


def _format_env_file(values: dict[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in values.items())


@pytest.fixture(scope="session")
def _e2e_session_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    session_dir = tmp_path_factory.mktemp("e2e-session")
    db_path = session_dir / "megaraid.db"
    database_url = f"sqlite:///{db_path}"
    storcli_stub = _write_storcli_stub(session_dir / "storcli-stub.sh")
    env = _build_env(
        database_url=database_url,
        storcli_path=str(storcli_stub),
        admin_password_hash=E2E_ADMIN_PASSWORD_HASH,
    )

    previous: dict[str, str | None] = {key: os.environ.get(key) for key in env}
    previous["MEGARAID_SKIP_STORCLI_PATH_VALIDATION"] = os.environ.get(
        "MEGARAID_SKIP_STORCLI_PATH_VALIDATION"
    )
    os.environ.update(env)
    os.environ.pop("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", None)

    from megaraid_dashboard.config import get_settings

    get_settings.cache_clear()

    try:
        yield env
    finally:
        for key, prior_value in previous.items():
            if prior_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prior_value
        get_settings.cache_clear()


@dataclass
class _LiveServerHandle:
    app: FastAPI
    url: str


@pytest.fixture(scope="session")
def _live_server_handle(_e2e_session_env: dict[str, str]) -> Iterator[_LiveServerHandle]:
    """Run the FastAPI app on a free loopback port for the entire test session.

    Startup polls for ``server.started`` with a hard timeout
    (``_SERVER_STARTUP_TIMEOUT_SECONDS``) so a misconfigured app fails fast
    instead of hanging. Shutdown signals ``server.should_exit`` and joins the
    worker thread with a matching timeout.
    """
    from megaraid_dashboard import app as app_module
    from megaraid_dashboard.config import Settings

    # Explicit defaults and values override inherited environment, and .env is never read.
    values = {
        name: field.default
        for name, field in Settings.model_fields.items()
        if not field.is_required()
    }
    values.update({name.lower(): value for name, value in _e2e_session_env.items()})
    settings = Settings(_env_file=None, **values)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "get_settings", lambda: settings)
        app = app_module.create_app()
    port = _free_port()
    tls_dir = Path(_e2e_session_env["STORCLI_PATH"]).parent
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(tls_dir / "key.pem"),
            "-out",
            str(tls_dir / "cert.pem"),
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1,DNS:localhost",
        ],
        check=True,
        capture_output=True,
    )
    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
        ssl_keyfile=str(tls_dir / "key.pem"),
        ssl_certfile=str(tls_dir / "cert.pem"),
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()

    deadline = time.monotonic() + _SERVER_STARTUP_TIMEOUT_SECONDS
    while not server.started:
        if not thread.is_alive():
            msg = "uvicorn worker exited before the server reached the started state"
            raise RuntimeError(msg)
        if time.monotonic() >= deadline:
            server.should_exit = True
            thread.join(timeout=_SERVER_SHUTDOWN_TIMEOUT_SECONDS)
            msg = (
                "timed out waiting for the e2e live_server to start within "
                f"{_SERVER_STARTUP_TIMEOUT_SECONDS:.1f}s"
            )
            raise RuntimeError(msg)
        time.sleep(_SERVER_STARTUP_POLL_INTERVAL_SECONDS)

    try:
        yield _LiveServerHandle(app=app, url=f"https://127.0.0.1:{port}")
    finally:
        server.should_exit = True
        thread.join(timeout=_SERVER_SHUTDOWN_TIMEOUT_SECONDS)


@pytest.fixture(scope="session")
def live_server(_live_server_handle: _LiveServerHandle) -> str:
    return _live_server_handle.url


@pytest.fixture
def fresh_db(tmp_path: Path, _live_server_handle: _LiveServerHandle) -> Iterator[str]:
    """Per-test SQLite DB initialised to the latest Alembic revision.

    The running ``live_server`` is session-scoped and its engine and
    sessionmaker were bound to the session DB during the FastAPI lifespan.
    To give each test a clean DB *without* restarting the server, this
    fixture creates a new SQLite file, upgrades it to head, and rebinds
    ``app.state.engine``, ``app.state.session_factory``, and
    ``app.state.health_engine`` on the running app to point at it. Route
    handlers re-read these attributes per request, so subsequent HTTP
    requests through ``live_server.url`` hit the fresh DB. On teardown the
    originals are restored and the per-test engines are disposed.
    """
    from megaraid_dashboard.db import get_engine, get_sessionmaker

    db_path = tmp_path / "megaraid.db"
    database_url = f"sqlite:///{db_path}"
    _alembic_upgrade(database_url)

    app = _live_server_handle.app
    new_engine = get_engine(database_url)
    new_health_engine = get_engine(
        database_url, sqlite_busy_timeout_ms=_HEALTH_CHECK_SQLITE_BUSY_TIMEOUT_MS
    )
    new_session_factory = get_sessionmaker(new_engine)

    original_engine: Engine = app.state.engine
    original_health_engine: Engine = app.state.health_engine
    original_session_factory = app.state.session_factory

    app.state.engine = new_engine
    app.state.health_engine = new_health_engine
    app.state.session_factory = new_session_factory

    try:
        yield database_url
    finally:
        app.state.engine = original_engine
        app.state.health_engine = original_health_engine
        app.state.session_factory = original_session_factory
        new_engine.dispose()
        new_health_engine.dispose()


@pytest.fixture
def test_admin_creds(tmp_path: Path, fresh_db: str) -> dict[str, str]:
    """Per-test admin credentials and env file.

    Username and password match what ``live_server`` was started with, so tests
    can authenticate against the session app while pointing other consumers
    (CLI, alembic, etc.) at ``fresh_db`` via ``env_file``.
    """
    storcli_stub = _write_storcli_stub(tmp_path / "storcli-stub.sh")
    env = _build_env(
        database_url=fresh_db,
        storcli_path=str(storcli_stub),
        admin_password_hash=E2E_ADMIN_PASSWORD_HASH,
    )
    env_file = tmp_path / "e2e.env"
    env_file.write_text(_format_env_file(env), encoding="utf-8")
    return {
        "username": E2E_ADMIN_USERNAME,
        "password": E2E_ADMIN_PASSWORD,
        "password_hash": E2E_ADMIN_PASSWORD_HASH,
        "database_url": fresh_db,
        "storcli_path": str(storcli_stub),
        "env_file": str(env_file),
    }


def _find_rate_limit_middleware(app: FastAPI) -> Any:
    from megaraid_dashboard.web.rate_limit import AuthRateLimitMiddleware

    current: Any = app.middleware_stack
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        if isinstance(current, AuthRateLimitMiddleware):
            return current
        current = getattr(current, "app", None)
    return None


@pytest.fixture(autouse=True)
def _reset_auth_rate_limit_attempts(
    _live_server_handle: _LiveServerHandle,
) -> Iterator[None]:
    # The session-scoped live_server keeps one in-memory attempts bucket across
    # tests; clear it so each test starts from a known state.
    middleware = _find_rate_limit_middleware(_live_server_handle.app)
    if middleware is not None:
        middleware._attempts.clear()
    yield


@pytest.fixture
def authenticated_page(
    browser: Browser,
    test_admin_creds: dict[str, str],
) -> Iterator[Page]:
    context = browser.new_context(
        ignore_https_errors=True,
        http_credentials={
            "username": test_admin_creds["username"],
            "password": test_admin_creds["password"],
        },
    )
    blocked: list[str] = []

    def local_browser_only(route: Any) -> None:
        from urllib.parse import urlsplit

        if urlsplit(route.request.url).hostname in {"127.0.0.1", "localhost", "::1"}:
            route.continue_()
        else:
            blocked.append("External browser request blocked")
            route.abort()

    context.route("**/*", local_browser_only)
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()
        assert not blocked


@pytest.fixture
def maintenance_mode(_live_server_handle: _LiveServerHandle) -> Iterator[None]:
    """Temporarily enable read/write controller operations for one e2e test."""
    original_settings = _live_server_handle.app.state.settings
    _live_server_handle.app.state.settings = original_settings.model_copy(
        update={"maintenance_mode": True}
    )
    try:
        yield
    finally:
        _live_server_handle.app.state.settings = original_settings


@pytest.fixture
def snapshot_with_drives(fresh_db: str) -> str:
    """Seed the per-test DB with a controller snapshot and eight physical drives.

    Inserts drives in enclosure 252 slots 0-7 so redesigned overview and detail
    pages render the full backplane. Writes directly to the fresh-per-test
    database, bypassing the storcli collector path while still exercising the
    route handlers end to end via the live server.
    """
    from datetime import UTC, datetime, timedelta

    from megaraid_dashboard.db import (
        CacheVaultSnapshot,
        ControllerSnapshot,
        PhysicalDriveMetricsHourly,
        PhysicalDriveSnapshot,
        VirtualDriveSnapshot,
        get_engine,
        get_sessionmaker,
    )

    engine = get_engine(fresh_db)
    try:
        session_factory = get_sessionmaker(engine)
        with session_factory() as session, session.begin():
            captured_at = datetime.now(UTC)
            snapshot = ControllerSnapshot(
                captured_at=captured_at,
                model_name="LSI MegaRAID SAS 9270CV-8i",
                serial_number="TEST123",
                firmware_version="4.230.40-3739",
                bios_version="6.30.03.0",
                driver_version="06.811.02.00",
                alarm_state="On",
                cv_present=True,
                bbu_present=False,
                roc_temperature_celsius=70,
                raw_json={
                    "Revision No": "B0",
                    "ChipRevision": "D1",
                    "Mfg Date": "04/16/14",
                    "Rework Date": "N/A",
                    "SAS Address": "500605b00abcde00",
                    "PCI Address": "00:03:00:00",
                    "Backend Port Count": "8",
                    "NVRAM Size": "32",
                    "Flash Size": "32",
                    "On Board Memory Size": "1024",
                    "Current Size of FW Cache (MB)": "2048",
                    "Alarm": "On",
                    "Patrol Read Reoccurrence": "168",
                    "foreign_config": {"present": False, "drive_count": 0, "digest": ""},
                },
            )
            session.add(snapshot)
            session.flush()
            session.add(
                CacheVaultSnapshot(
                    snapshot_id=snapshot.id,
                    type="CVPM02",
                    state="Optimal",
                    temperature_celsius=31,
                    pack_energy="Good",
                    capacitance_percent=98,
                    replacement_required=False,
                    next_learn_cycle=captured_at + timedelta(days=7),
                )
            )
            session.add(
                VirtualDriveSnapshot(
                    snapshot_id=snapshot.id,
                    vd_id=0,
                    name="data",
                    raid_level="RAID5",
                    size_bytes=18_000_000_000_000,
                    state="Optl",
                    access="RW",
                    cache="RWBD",
                )
            )
            for slot_id in range(8):
                serial_number = f"WCA275678{slot_id:03d}"
                session.add(
                    PhysicalDriveSnapshot(
                        snapshot_id=snapshot.id,
                        enclosure_id=252,
                        slot_id=slot_id,
                        device_id=slot_id,
                        model="WDC WD30EFRX-68EUZN0",
                        serial_number=serial_number,
                        firmware_version="MF8OA8B0",
                        size_bytes=3_000_000_000_000,
                        interface="SATA",
                        media_type="HDD",
                        state="Onln",
                        disk_group_id=0,
                        temperature_celsius=35,
                        media_errors=0,
                        other_errors=0,
                        predictive_failures=0,
                        smart_alert=False,
                        sas_address=f"0x5000c5000000{slot_id:04d}",
                    )
                )
                for hour_offset in range(3):
                    session.add(
                        PhysicalDriveMetricsHourly(
                            bucket_start=captured_at - timedelta(hours=hour_offset),
                            enclosure_id=252,
                            slot_id=slot_id,
                            serial_number=serial_number,
                            temperature_celsius_min=33 + slot_id,
                            temperature_celsius_max=36 + slot_id,
                            temperature_celsius_avg=34.5 + slot_id,
                            temperature_sample_count=1,
                            media_errors_max=0,
                            other_errors_max=0,
                            predictive_failures_max=0,
                            sample_count=1,
                        )
                    )
    finally:
        engine.dispose()
    return fresh_db


def next_observation_time(previous: datetime) -> datetime:
    """HTML and the HTTP Date header distinguish whole seconds on the server."""
    now = datetime.now(UTC)
    assert previous <= now, "the baseline must already be observable"
    boundary = previous.replace(microsecond=0) + timedelta(seconds=1)
    if boundary > now:
        time.sleep((boundary - now).total_seconds())
    captured = datetime.now(UTC)
    assert captured >= boundary
    return captured


def wait_for_live_update(page: Page, timeout: int = 35_000) -> None:
    """Wait until live-refresh.js swaps a live region (``live:updated`` event)."""
    page.evaluate(
        """timeoutMs => new Promise((resolve, reject) => {
          const timer = window.setTimeout(() => {
            document.removeEventListener("live:updated", onUpdate);
            reject(new Error("timed out waiting for live:updated"));
          }, timeoutMs);
          function onUpdate() {
            window.clearTimeout(timer);
            resolve();
          }
          document.addEventListener("live:updated", onUpdate, { once: true });
        })""",
        timeout,
    )


def assert_chart_height_within(page: Page, selector: str, max_height_px: int) -> None:
    """Assert a rendered chart canvas stays within a pixel height bound."""
    expect(page.locator(selector)).to_be_visible()
    height = page.evaluate(
        """selector => {
          const element = document.querySelector(selector);
          return element ? element.getBoundingClientRect().height : -1;
        }""",
        selector,
    )
    assert 0 < height <= max_height_px


def login_and_navigate(page: Page, path: str) -> None:
    """Navigate with HTTP basic credentials already configured on the context."""
    response = page.goto(path)
    assert response is not None
    assert response.status == 200
    cookies = [cookie for cookie in page.context.cookies() if cookie["name"] == "__Host-csrf"]
    assert len(cookies) == 1
    assert cookies[0]["secure"] is True
    assert cookies[0]["path"] == "/"
    assert cookies[0]["sameSite"] == "Strict"


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    return {**browser_context_args, "ignore_https_errors": True}


@pytest.fixture(autouse=True)
def fake_storcli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _live_server_handle: _LiveServerHandle,
) -> Iterator[FakeStorcli]:
    """All application subprocesses must be this test's exact executable; never sudo."""
    import asyncio

    from megaraid_dashboard.storcli.runner import run_storcli
    from megaraid_dashboard.web import routes

    fake = FakeStorcli.create(tmp_path / "fake")
    app = _live_server_handle.app
    original = app.state.settings
    app.state.settings = original.model_copy(
        update={
            "storcli_path": str(fake.path),
            "storcli_use_sudo": False,
            "maintenance_mode": False,
            "destructive_mode": False,
        }
    )
    spawn = asyncio.create_subprocess_exec

    async def guarded_spawn(program: str, *args: Any, **kwargs: Any) -> Any:
        assert program == str(fake.path), "Only the temporary fake executable may run"
        return await spawn(program, *args, **kwargs)

    async def bounded_runner(args: list[str], **kwargs: Any) -> dict[str, Any]:
        assert kwargs["binary_path"] == str(fake.path)
        assert kwargs["use_sudo"] is False
        return await run_storcli(args, **kwargs, timeout_seconds=0.5)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", guarded_spawn)
    monkeypatch.setattr(routes, "run_storcli", bounded_runner)
    # Block notification and other outbound connections in the application process.
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex

    def assert_local(address: Any) -> None:
        if isinstance(address, tuple):
            assert address[0] in {"127.0.0.1", "::1", "localhost"}, "External networking forbidden"

    def local_connect(sock: socket.socket, address: Any) -> Any:
        assert_local(address)
        return connect(sock, address)

    def local_connect_ex(sock: socket.socket, address: Any) -> Any:
        assert_local(address)
        return connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", local_connect_ex)
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def temporary_database(conn: Any, *args: Any) -> None:
        database = conn.engine.url.database
        assert conn.engine.url.get_backend_name() == "sqlite"
        assert database is not None and Path(database).resolve().is_relative_to(tmp_path.parent)

    def temporary_connection(dialect: Any, record: Any, args: Any, kwargs: Any) -> None:
        assert dialect.name == "sqlite", "Only temporary SQLite databases may be opened"
        assert Path(args[0]).resolve().is_relative_to(tmp_path.parent)

    event.listen(Engine, "do_connect", temporary_connection)
    event.listen(Engine, "before_cursor_execute", temporary_database)
    try:
        yield fake
    finally:
        event.remove(Engine, "before_cursor_execute", temporary_database)
        event.remove(Engine, "do_connect", temporary_connection)
        app.state.settings = original
