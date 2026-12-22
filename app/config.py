"""Application configuration and secret-redacting logging utilities."""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Iterable

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "OmniRoute Quota Predictor"
    app_env: str = "production"
    app_port: int = 8128

    omniroute_base_url: str = "http://localhost:20128"
    omniroute_api_token: str = ""
    omniroute_dashboard_password: str = ""
    omniroute_timeout_seconds: float = 15.0

    database_url: str = "sqlite:///./data/predictor.db"

    collection_interval_seconds: int = 60
    analytics_interval_seconds: int = 300

    timezone: str = "America/Sao_Paulo"

    dashboard_username: str = "admin"
    dashboard_password: str = ""

    cors_origins: str = "http://localhost:8128"
    rate_limit_per_minute: int = 120
    log_level: str = "INFO"

    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def secret_values(self) -> list[str]:
        """Return non-empty secret values that must never appear in logs."""
        values = [
            self.omniroute_api_token,
            self.omniroute_dashboard_password,
            self.dashboard_password,
        ]
        return [v for v in values if v]


_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9\-_]{6,}")


def redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Redact known secrets and token patterns from log messages or error strings."""
    if not text:
        return text
    result = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            result = result.replace(secret, "***REDACTED***")
    result = _BEARER_RE.sub(r"\1***REDACTED***", result)
    result = _SK_RE.sub("sk-***REDACTED***", result)
    return result


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips secrets from log records."""

    def __init__(self, secrets_provider):
        super().__init__()
        self._secrets_provider = secrets_provider

    def filter(self, record: logging.LogRecord) -> bool:
        secrets = self._secrets_provider()
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg, secrets)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a, secrets) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v, secrets) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(settings: Settings) -> None:
    """Configure root logging with secret redaction."""
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    redactor = SecretRedactingFilter(settings.secret_values)
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(redactor)


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
