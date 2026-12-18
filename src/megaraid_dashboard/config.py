from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_STORCLI_PATH_VALIDATION_BYPASS_ENV = "MEGARAID_SKIP_STORCLI_PATH_VALIDATION"
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _env_flag_is_truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in _TRUTHY_ENV_VALUES


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=False,
        env_file=".env",
        env_file_encoding="utf-8",
    )

    alert_smtp_host: str = Field(...)
    alert_smtp_port: int = Field(...)
    alert_smtp_user: str = Field(...)
    alert_smtp_password: str = Field(...)
    alert_from: str = Field(...)
    alert_to: str = Field(...)
    alert_smtp_use_starttls: bool = True
    alert_severity_threshold: str = "critical"
    alert_suppress_window_minutes: int = 60
    alert_throttle_per_hour: int = 20
    dashboard_public_url: str = ""
    telegram_enabled: bool = False
    telegram_bot_token_file: str = ""
    telegram_chat_id: str = ""
    telegram_warning_confirm_minutes: int = 15
    collector_stale_alert_minutes: int = 15
    auth_rate_limit_per_minute: int = 5
    auth_rate_limit_burst: int = 2
    trusted_proxy_ips: str = ""
    admin_username: str = Field(...)
    admin_password_hash: str = Field(...)
    storcli_path: str = Field(...)
    storcli_use_sudo: bool = False
    controller_read_only: bool = True
    controller_action_capability: Literal["none", "locate", "full-supported-actions"] = "none"
    controller_command_policy: str = ""
    maintenance_mode: bool = False
    destructive_mode: bool = False
    metrics_interval_seconds: int = Field(...)
    metrics_raw_retention_days: int = 30
    metrics_hourly_retention_days: int = 365
    git_sha: str = "unknown"
    store_raw_snapshot_payload: bool = False
    collector_enabled: bool = True
    collector_lock_path: str = "/tmp/megaraid-dashboard-collector.lock"
    metrics_enabled: bool = True
    metrics_listen_address: str = "127.0.0.1"
    metrics_port: int = 8091
    metrics_lock_path: str = "/tmp/megaraid-dashboard-metrics.lock"
    temp_warning_celsius: int = 55
    temp_critical_celsius: int = 60
    temp_hysteresis_celsius: int = 5
    roc_temp_warning_celsius: int = 95
    roc_temp_critical_celsius: int = 105
    roc_temp_hysteresis_celsius: int = 5
    cv_capacitance_warning_percent: int = 70
    disk_warning_free_mb: int = 500
    disk_critical_free_mb: int = 100
    disk_check_interval_minutes: int = 60
    database_url: str = "sqlite:///./megaraid.db"
    log_level: str = Field(...)

    @field_validator("storcli_path")
    @classmethod
    def _validate_storcli_path(cls, value: str) -> str:
        if _env_flag_is_truthy(os.environ.get(_STORCLI_PATH_VALIDATION_BYPASS_ENV)):
            return value
        path = Path(value)
        if not path.is_absolute():
            msg = f"storcli_path must be absolute, got: {value!r}"
            raise ValueError(msg)
        if not path.exists():
            msg = f"storcli_path does not exist: {value!r}"
            raise ValueError(msg)
        if not path.is_file():
            msg = f"storcli_path is not a regular file: {value!r}"
            raise ValueError(msg)
        if not os.access(path, os.X_OK):
            msg = f"storcli_path is not executable: {value!r}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def validate_runtime_values(self) -> Settings:
        if self.metrics_interval_seconds <= 0:
            msg = "metrics_interval_seconds must be positive"
            raise ValueError(msg)
        if self.metrics_raw_retention_days <= 0:
            msg = "metrics_raw_retention_days must be positive"
            raise ValueError(msg)
        if self.metrics_hourly_retention_days <= 0:
            msg = "metrics_hourly_retention_days must be positive"
            raise ValueError(msg)
        if self.metrics_hourly_retention_days < self.metrics_raw_retention_days:
            msg = "metrics_hourly_retention_days must be at least metrics_raw_retention_days"
            raise ValueError(msg)
        if not 1 <= self.cv_capacitance_warning_percent <= 100:
            msg = "cv_capacitance_warning_percent must be between 1 and 100"
            raise ValueError(msg)
        if self.disk_warning_free_mb <= 0:
            msg = "disk_warning_free_mb must be positive"
            raise ValueError(msg)
        if self.disk_critical_free_mb <= 0:
            msg = "disk_critical_free_mb must be positive"
            raise ValueError(msg)
        if self.disk_critical_free_mb >= self.disk_warning_free_mb:
            msg = "disk_critical_free_mb must be less than disk_warning_free_mb"
            raise ValueError(msg)
        if self.disk_check_interval_minutes <= 0:
            msg = "disk_check_interval_minutes must be positive"
            raise ValueError(msg)
        if not self.collector_lock_path.strip():
            msg = "collector_lock_path must not be empty"
            raise ValueError(msg)
        if not self.metrics_listen_address.strip():
            msg = "metrics_listen_address must not be empty"
            raise ValueError(msg)
        if not self.metrics_lock_path.strip():
            msg = "metrics_lock_path must not be empty"
            raise ValueError(msg)
        if not 1 <= self.metrics_port <= 65535:
            msg = "metrics_port must be 1..65535"
            raise ValueError(msg)
        if self.temp_critical_celsius <= self.temp_warning_celsius:
            msg = "temp_critical_celsius must be greater than temp_warning_celsius"
            raise ValueError(msg)
        if self.temp_hysteresis_celsius < 1:
            msg = "temp_hysteresis_celsius must be at least 1"
            raise ValueError(msg)
        if self.temp_hysteresis_celsius >= self.temp_warning_celsius:
            msg = "temp_hysteresis_celsius must be less than temp_warning_celsius"
            raise ValueError(msg)
        if not 40 <= self.roc_temp_warning_celsius <= 130:
            msg = "roc_temp_warning_celsius must be between 40 and 130"
            raise ValueError(msg)
        if not 40 <= self.roc_temp_critical_celsius <= 130:
            msg = "roc_temp_critical_celsius must be between 40 and 130"
            raise ValueError(msg)
        if self.roc_temp_critical_celsius <= self.roc_temp_warning_celsius:
            msg = "roc_temp_critical_celsius must be greater than roc_temp_warning_celsius"
            raise ValueError(msg)
        if self.roc_temp_hysteresis_celsius < 1:
            msg = "roc_temp_hysteresis_celsius must be at least 1"
            raise ValueError(msg)
        if self.roc_temp_hysteresis_celsius >= self.roc_temp_warning_celsius:
            msg = "roc_temp_hysteresis_celsius must be less than roc_temp_warning_celsius"
            raise ValueError(msg)
        if self.alert_smtp_port <= 0:
            msg = "alert_smtp_port must be positive"
            raise ValueError(msg)
        if self.alert_severity_threshold not in {"info", "warning", "critical"}:
            msg = "alert_severity_threshold must be one of info, warning, critical"
            raise ValueError(msg)
        if self.alert_suppress_window_minutes <= 0:
            msg = "alert_suppress_window_minutes must be positive"
            raise ValueError(msg)
        if self.alert_throttle_per_hour <= 0:
            msg = "alert_throttle_per_hour must be positive"
            raise ValueError(msg)
        if self.telegram_warning_confirm_minutes <= 0:
            msg = "telegram_warning_confirm_minutes must be positive"
            raise ValueError(msg)
        if self.collector_stale_alert_minutes <= 0:
            msg = "collector_stale_alert_minutes must be positive"
            raise ValueError(msg)
        if self.auth_rate_limit_per_minute <= 0:
            msg = "auth_rate_limit_per_minute must be positive"
            raise ValueError(msg)
        if self.auth_rate_limit_burst < 0:
            msg = "auth_rate_limit_burst must be non-negative"
            raise ValueError(msg)
        if self.auth_rate_limit_burst > self.auth_rate_limit_per_minute:
            msg = "auth_rate_limit_burst must not exceed auth_rate_limit_per_minute"
            raise ValueError(msg)
        for trusted_proxy_ip in _split_csv(self.trusted_proxy_ips):
            try:
                ipaddress.ip_network(trusted_proxy_ip, strict=False)
            except ValueError as exc:
                msg = "trusted_proxy_ips must contain only IP addresses or CIDR networks"
                raise ValueError(msg) from exc
        return self


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=False,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./megaraid.db"


@lru_cache
def get_settings() -> Settings:
    # BaseSettings reads required fields from environment sources at runtime.
    return Settings()  # type: ignore[call-arg]


def get_database_url() -> str:
    return DatabaseSettings().database_url


def _split_csv(value: str) -> list[str]:
    return [entry.strip() for entry in value.split(",") if entry.strip()]
