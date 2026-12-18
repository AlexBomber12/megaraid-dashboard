from pathlib import Path

import pytest
from pydantic import ValidationError

from megaraid_dashboard.config import Settings, get_database_url

REQUIRED_ENV = {
    "ALERT_SMTP_HOST": "smtp.example.test",
    "ALERT_SMTP_PORT": "587",
    "ALERT_SMTP_USER": "alert@example.test",
    "ALERT_SMTP_PASSWORD": "test-token",
    "ALERT_FROM": "alert@example.test",
    "ALERT_TO": "ops@example.test",
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD_HASH": "test-bcrypt-hash",
    "STORCLI_PATH": "/usr/local/sbin/storcli64",
    "METRICS_INTERVAL_SECONDS": "300",
    "DATABASE_URL": "sqlite:///./megaraid.db",
    "LOG_LEVEL": "INFO",
}


def set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)


def missing_fields(error: ValidationError) -> set[str]:
    return {str(detail["loc"][0]) for detail in error.errors()}


def test_admin_credentials_are_required(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    set_required_env(monkeypatch)
    monkeypatch.delenv("ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings()

    assert {"admin_username", "admin_password_hash"} <= missing_fields(exc_info.value)


def test_smtp_credentials_are_required(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    set_required_env(monkeypatch)
    monkeypatch.delenv("ALERT_SMTP_USER", raising=False)
    monkeypatch.delenv("ALERT_SMTP_PASSWORD", raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings()

    assert {"alert_smtp_user", "alert_smtp_password"} <= missing_fields(exc_info.value)


def test_database_url_loads_without_full_runtime_settings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///custom.db")

    assert get_database_url() == "sqlite:///custom.db"


def test_temperature_threshold_defaults_validate(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)

    settings = Settings()

    assert settings.temp_warning_celsius == 55
    assert settings.temp_critical_celsius == 60
    assert settings.temp_hysteresis_celsius == 5
    assert settings.roc_temp_warning_celsius == 95
    assert settings.roc_temp_critical_celsius == 105
    assert settings.roc_temp_hysteresis_celsius == 5
    assert settings.cv_capacitance_warning_percent == 70
    assert settings.collector_enabled is True
    assert settings.collector_lock_path == "/tmp/megaraid-dashboard-collector.lock"
    assert settings.metrics_lock_path == "/tmp/megaraid-dashboard-metrics.lock"
    assert settings.auth_rate_limit_per_minute == 5
    assert settings.auth_rate_limit_burst == 2
    assert settings.trusted_proxy_ips == ""
    assert settings.disk_warning_free_mb == 500
    assert settings.disk_critical_free_mb == 100
    assert settings.disk_check_interval_minutes == 60


def test_temperature_critical_must_exceed_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("TEMP_WARNING_CELSIUS", "60")
    monkeypatch.setenv("TEMP_CRITICAL_CELSIUS", "60")

    with pytest.raises(ValidationError, match="temp_critical_celsius"):
        Settings()


def test_temperature_hysteresis_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("TEMP_HYSTERESIS_CELSIUS", "0")

    with pytest.raises(ValidationError, match="temp_hysteresis_celsius"):
        Settings()


def test_temperature_hysteresis_must_be_below_warning_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("TEMP_HYSTERESIS_CELSIUS", "55")

    with pytest.raises(ValidationError, match="temp_hysteresis_celsius"):
        Settings()


@pytest.mark.parametrize("value", ["39", "131"])
def test_roc_temperature_warning_must_be_plausible_range(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_WARNING_CELSIUS", value)

    with pytest.raises(
        ValidationError,
        match="roc_temp_warning_celsius must be between 40 and 130",
    ):
        Settings()


@pytest.mark.parametrize("value", ["39", "131"])
def test_roc_temperature_critical_must_be_plausible_range(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_CRITICAL_CELSIUS", value)

    with pytest.raises(
        ValidationError,
        match="roc_temp_critical_celsius must be between 40 and 130",
    ):
        Settings()


def test_roc_temperature_critical_must_exceed_warning_when_equal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_WARNING_CELSIUS", "95")
    monkeypatch.setenv("ROC_TEMP_CRITICAL_CELSIUS", "95")

    with pytest.raises(
        ValidationError,
        match="roc_temp_critical_celsius must be greater than roc_temp_warning_celsius",
    ):
        Settings()


def test_roc_temperature_critical_must_exceed_warning_when_lower(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_WARNING_CELSIUS", "95")
    monkeypatch.setenv("ROC_TEMP_CRITICAL_CELSIUS", "90")

    with pytest.raises(
        ValidationError,
        match="roc_temp_critical_celsius must be greater than roc_temp_warning_celsius",
    ):
        Settings()


def test_roc_temperature_hysteresis_must_be_positive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_HYSTERESIS_CELSIUS", "0")

    with pytest.raises(
        ValidationError,
        match="roc_temp_hysteresis_celsius must be at least 1",
    ):
        Settings()


@pytest.mark.parametrize("value", ["95", "96"])
def test_roc_temperature_hysteresis_must_be_below_warning_threshold(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("ROC_TEMP_WARNING_CELSIUS", "95")
    monkeypatch.setenv("ROC_TEMP_HYSTERESIS_CELSIUS", value)

    with pytest.raises(
        ValidationError,
        match="roc_temp_hysteresis_celsius must be less than roc_temp_warning_celsius",
    ):
        Settings()


def test_metrics_interval_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("METRICS_INTERVAL_SECONDS", "0")

    with pytest.raises(ValidationError, match="metrics_interval_seconds"):
        Settings()


def test_disk_warning_free_mb_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("DISK_WARNING_FREE_MB", "0")

    with pytest.raises(ValidationError, match="disk_warning_free_mb"):
        Settings()


def test_disk_critical_free_mb_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("DISK_CRITICAL_FREE_MB", "0")

    with pytest.raises(ValidationError, match="disk_critical_free_mb"):
        Settings()


def test_disk_critical_free_mb_must_be_less_than_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("DISK_WARNING_FREE_MB", "500")
    monkeypatch.setenv("DISK_CRITICAL_FREE_MB", "500")

    with pytest.raises(
        ValidationError,
        match="disk_critical_free_mb must be less than disk_warning_free_mb",
    ):
        Settings()


def test_disk_check_interval_minutes_must_be_positive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("DISK_CHECK_INTERVAL_MINUTES", "0")

    with pytest.raises(ValidationError, match="disk_check_interval_minutes"):
        Settings()


def test_collector_lock_path_must_not_be_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("COLLECTOR_LOCK_PATH", " ")

    with pytest.raises(ValidationError, match="collector_lock_path"):
        Settings()


def test_metrics_lock_path_must_not_be_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("METRICS_LOCK_PATH", " ")

    with pytest.raises(ValidationError, match="metrics_lock_path"):
        Settings()


def test_auth_rate_limit_per_minute_must_be_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "0")

    with pytest.raises(ValidationError, match="auth_rate_limit_per_minute"):
        Settings()


def test_auth_rate_limit_burst_must_be_non_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("AUTH_RATE_LIMIT_BURST", "-1")

    with pytest.raises(ValidationError, match="auth_rate_limit_burst"):
        Settings()


def test_auth_rate_limit_burst_must_not_exceed_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "5")
    monkeypatch.setenv("AUTH_RATE_LIMIT_BURST", "6")

    with pytest.raises(ValidationError, match="auth_rate_limit_burst"):
        Settings()


def test_trusted_proxy_ips_must_be_addresses_or_networks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,not-an-ip")

    with pytest.raises(ValidationError, match="trusted_proxy_ips"):
        Settings()


@pytest.mark.parametrize(
    ("env_name", "error_match"),
    [
        ("METRICS_RAW_RETENTION_DAYS", "metrics_raw_retention_days"),
        ("METRICS_HOURLY_RETENTION_DAYS", "metrics_hourly_retention_days"),
    ],
)
def test_retention_windows_must_be_positive(
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    error_match: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv(env_name, "0")

    with pytest.raises(ValidationError, match=error_match):
        Settings()


@pytest.mark.parametrize("value", ["0", "101"])
def test_cv_capacitance_warning_percent_must_be_percent_range(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("CV_CAPACITANCE_WARNING_PERCENT", value)

    with pytest.raises(ValidationError, match="cv_capacitance_warning_percent"):
        Settings()


def _make_storcli_stub(directory: Path, *, name: str = "storcli64") -> Path:
    stub = directory / name
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stub.chmod(0o755)
    return stub


def test_storcli_path_validator_accepts_executable_absolute_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.delenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", raising=False)
    stub = _make_storcli_stub(tmp_path)
    monkeypatch.setenv("STORCLI_PATH", str(stub))

    settings = Settings()

    assert settings.storcli_path == str(stub)


def test_storcli_path_validator_rejects_relative_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.delenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", raising=False)
    monkeypatch.setenv("STORCLI_PATH", "relative/storcli64")

    with pytest.raises(ValidationError, match="storcli_path must be absolute"):
        Settings()


def test_storcli_path_validator_rejects_missing_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.delenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", raising=False)
    missing = tmp_path / "does-not-exist" / "storcli64"
    monkeypatch.setenv("STORCLI_PATH", str(missing))

    with pytest.raises(ValidationError, match="storcli_path does not exist"):
        Settings()


def test_storcli_path_validator_rejects_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.delenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", raising=False)
    directory = tmp_path / "storcli-dir"
    directory.mkdir()
    monkeypatch.setenv("STORCLI_PATH", str(directory))

    with pytest.raises(ValidationError, match="storcli_path is not a regular file"):
        Settings()


def test_storcli_path_validator_rejects_non_executable_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.delenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", raising=False)
    non_exec = tmp_path / "storcli64"
    non_exec.write_text("#!/bin/sh\n", encoding="utf-8")
    non_exec.chmod(0o644)
    monkeypatch.setenv("STORCLI_PATH", str(non_exec))

    with pytest.raises(ValidationError, match="storcli_path is not executable"):
        Settings()


@pytest.mark.parametrize("bypass_value", ["0", "false", "False", "no", "off", " ", ""])
def test_storcli_path_validator_runs_when_bypass_is_falsy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bypass_value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", bypass_value)
    missing = tmp_path / "does-not-exist" / "storcli64"
    monkeypatch.setenv("STORCLI_PATH", str(missing))

    with pytest.raises(ValidationError, match="storcli_path does not exist"):
        Settings()


@pytest.mark.parametrize("bypass_value", ["1", "true", "TRUE", "yes", "On", " 1 "])
def test_storcli_path_validator_skipped_when_bypass_is_truthy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    bypass_value: str,
) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("MEGARAID_SKIP_STORCLI_PATH_VALIDATION", bypass_value)
    missing = tmp_path / "does-not-exist" / "storcli64"
    monkeypatch.setenv("STORCLI_PATH", str(missing))

    settings = Settings()

    assert settings.storcli_path == str(missing)


def test_retention_rejects_split_daily_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    set_required_env(monkeypatch)
    monkeypatch.setenv("METRICS_RAW_RETENTION_DAYS", "2")
    monkeypatch.setenv("METRICS_HOURLY_RETENTION_DAYS", "1")
    with pytest.raises(ValidationError, match="metrics_hourly_retention_days"):
        Settings()
    monkeypatch.setenv("METRICS_RAW_RETENTION_DAYS", "1")
    assert Settings().metrics_hourly_retention_days == 1
