"""Tells the nurse by email about doses that need attention, once per dose."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import Engine, func, or_, select, update

from . import mailer
from .config import ALERT_AFTER_HOURS, MAX_SEND_ATTEMPTS, Settings, to_local, utc_now
from .db import patients, reminders

log = logging.getLogger(__name__)


def reason(row, now_utc: datetime) -> str | None:
    """Why this reminder needs the nurse, or None. Add new kinds of alert here."""
    if row.response == "taken":
        return None
    if row.response == "not_taken":
        return "said the dose was not taken"
    if row.delivery == "sent" and now_utc >= row.sent_at + timedelta(hours=ALERT_AFTER_HOURS):
        return f"has not answered for {ALERT_AFTER_HOURS} hours"
    if row.delivery == "skipped" or (
        row.delivery == "failed" and row.attempts >= MAX_SEND_ATTEMPTS
    ):
        return "did not get the reminder, the email could not be sent in time"
    return None


def send_new(engine: Engine, settings: Settings, now_utc: datetime | None = None) -> int:
    """Send one email covering every new problem since yesterday. Returns how many it lists."""
    if not (settings.email_ready and settings.nurse_email):
        return 0
    now_utc = now_utc or utc_now()
    since = to_local(now_utc, settings.timezone).date() - timedelta(days=1)
    tries = func.coalesce(reminders.c.alert_attempts, 0)
    open_ones = (reminders.c.alerted_at.is_(None), tries < MAX_SEND_ATTEMPTS)
    with engine.connect() as con:
        rows = con.execute(
            select(reminders, patients.c.name)
            .join(patients, patients.c.patient_id == reminders.c.patient_id)
            .where(
                reminders.c.due_date >= since,
                *open_ones,
                or_(reminders.c.response.is_(None), reminders.c.response != "taken"),
            )
            .order_by(reminders.c.due_date, reminders.c.dose_time)
        ).all()

    ids, lines = [], []
    for row in rows:
        why = reason(row, now_utc)
        if not why:
            continue
        with engine.begin() as con:  # claim it, so two processes never both alert
            claimed = con.execute(
                update(reminders)
                .where(reminders.c.id == row.id, *open_ones)
                .values(alerted_at=now_utc, alert_attempts=tries + 1)
            ).rowcount
        if claimed:
            ids.append(row.id)
            lines.append(
                f"{row.name} {why}: {row.medication}, {row.due_date:%d %b} at {row.dose_time}"
            )
    if not lines:
        return 0
    try:
        mailer.send(settings, mailer.nurse_alert(settings, lines))
    except Exception as exc:
        log.warning("Nurse alert failed: %s", type(exc).__name__)
        with engine.begin() as con:
            con.execute(update(reminders).where(reminders.c.id.in_(ids)).values(alerted_at=None))
        return 0
    return len(lines)
