"""Settings, read from Streamlit secrets first, then environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SOURCE_CSV = ROOT / "data" / "raw" / "raw_patients_data.csv"

# A reminder that could not go out within this many hours of the dose time is
# not sent at all: a late "take your medicine" email could cause a wrong dose.
LATE_LIMIT_HOURS = 3
MAX_SEND_ATTEMPTS = 3
# The nurse is alerted when a patient has not answered for this many hours.
ALERT_AFTER_HOURS = 2
DEFAULT_TIMEZONE = "Asia/Amman"
# Patients can answer until the end of the day after the dose.
ANSWER_DAYS = 1
# Share of reminders confirmed as taken that makes a patient "cooperating".
COOPERATING_FROM = 0.8


def setting(name: str, default: str = "") -> str:
    try:
        import streamlit as st

        value = str(st.secrets.get(name, "")).strip()
        if value:
            return value
    except Exception:  # no secrets file: fall through to the environment
        pass
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    app_url: str
    timezone: str
    database_url: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_from: str
    nurse_email: str
    nurse_password: str

    @property
    def email_ready(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def link_is_local(self) -> bool:
        return "localhost" in self.app_url or "127.0.0.1" in self.app_url


def load_settings() -> Settings:
    user = setting("SMTP_USER")
    return Settings(
        app_url=(setting("APP_URL") or "http://localhost:8501").rstrip("/"),
        timezone=setting("APP_TIMEZONE") or DEFAULT_TIMEZONE,
        database_url=setting("DATABASE_URL"),
        smtp_host=setting("SMTP_HOST"),
        smtp_port=int(setting("SMTP_PORT") or 587),
        smtp_user=user,
        smtp_password=setting("SMTP_PASSWORD"),
        smtp_from=setting("SMTP_FROM") or user,
        nurse_email=setting("NURSE_EMAIL"),
        nurse_password=setting("NURSE_PASSWORD"),
    )


def utc_now() -> datetime:
    """Current time as naive UTC, the form stored in the database."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(moment: datetime, tz: str) -> datetime:
    """Naive UTC to naive local time."""
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).replace(tzinfo=None)


def to_utc(moment: datetime, tz: str) -> datetime:
    """Naive local time to naive UTC."""
    return moment.replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc).replace(tzinfo=None)
