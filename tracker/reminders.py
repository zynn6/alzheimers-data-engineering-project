"""Creates, sends and records the daily reminders.

jobs.py decides when this runs. Running it often, or from several places at
once, never sends a reminder twice.
"""

from __future__ import annotations

import logging
import secrets
from datetime import date, datetime, timedelta

from sqlalchemy import Engine, and_, insert, select, update
from sqlalchemy.exc import IntegrityError

from . import mailer
from .care import ALZHEIMER, course_status
from .config import (
    ANSWER_DAYS,
    LATE_LIMIT_HOURS,
    MAX_SEND_ATTEMPTS,
    Settings,
    to_local,
    to_utc,
    utc_now,
)
from .db import bronze_answers, courses, patients, reminders

log = logging.getLogger(__name__)
SENDABLE = ("queued", "preview", "failed")
CATCH_UP_DAYS = 7


def _reminder(engine: Engine, course, day: date, delivery: str = "queued"):
    """The reminder for this course and day, created if it does not exist."""
    mine = select(reminders).where(reminders.c.course_id == course.id, reminders.c.due_date == day)
    with engine.connect() as con:
        row = con.execute(mine).first()
    if row is None:
        try:
            with engine.begin() as con:
                con.execute(
                    insert(reminders).values(
                        course_id=course.id,
                        patient_id=course.patient_id,
                        medication=course.medication,
                        due_date=day,
                        dose_time=course.dose_time,
                        token=secrets.token_urlsafe(32),
                        delivery=delivery,
                        attempts=0,
                    )
                )
        except IntegrityError:
            pass  # another process created it first
        with engine.connect() as con:
            row = con.execute(mine).first()
    return row


def _set(engine: Engine, reminder_id: int, **values) -> None:
    with engine.begin() as con:
        con.execute(update(reminders).where(reminders.c.id == reminder_id).values(**values))


def _deliver(engine: Engine, settings: Settings, row, person) -> str:
    if not settings.email_ready:
        if row.delivery == "queued":
            _set(engine, row.id, delivery="preview")
        return "preview"
    # Claim the row first. If the app dies mid-send it stays "sending" and is
    # never resent: a second email could lead to a second dose.
    with engine.begin() as con:
        claimed = con.execute(
            update(reminders)
            .where(
                reminders.c.id == row.id,
                reminders.c.delivery.in_(SENDABLE),
                reminders.c.response.is_(None),
                # Checked again here, in case the nurse stopped the course a moment ago.
                reminders.c.course_id.in_(select(courses.c.id).where(courses.c.stopped.is_(False))),
            )
            .values(delivery="sending", attempts=reminders.c.attempts + 1)
        ).rowcount
    if not claimed:
        return "unchanged"
    try:
        msg = mailer.reminder_email(
            settings, person.email, person.name, row.medication, row.dose_time, row.token
        )
        mailer.send(settings, msg)
    except Exception as exc:
        # The type only: SMTP errors can repeat the patient's address.
        log.warning("Reminder %s failed: %s", row.id, type(exc).__name__)
        _set(engine, row.id, delivery="failed", error=type(exc).__name__)
        return "failed"
    _set(engine, row.id, delivery="sent", error=None, sent_at=utc_now())
    return "sent"


def _reachable(engine: Engine):
    """(course, patient) pairs that may be emailed."""
    with engine.connect() as con:
        people = {
            p.patient_id: p
            for p in con.execute(
                select(patients).where(
                    patients.c.diagnosis == ALZHEIMER,
                    patients.c.consent.is_(True),
                    patients.c.email.is_not(None),
                )
            )
        }
        rows = con.execute(
            select(courses).where(
                and_(courses.c.stopped.is_(False), courses.c.patient_id.in_(people))
            )
        ).all()
    return [(c, people[c.patient_id]) for c in rows]


def send_due(engine: Engine, settings: Settings, now_utc: datetime | None = None) -> dict:
    """Send every reminder that is due. Returns how many ended in each state."""
    now = to_local(now_utc or utc_now(), settings.timezone)
    counts: dict[str, int] = {}
    for course, person in _reachable(engine):
        if course_status(course, now.date()) not in ("Active", "Finished"):
            continue
        clock = datetime.strptime(course.dose_time, "%H:%M").time()
        created = to_local(course.created_at, settings.timezone).replace(second=0, microsecond=0)
        for back in range(CATCH_UP_DAYS, -1, -1):
            day = now.date() - timedelta(days=back)
            due = datetime.combine(day, clock)
            if not course.start_date <= day <= course.end_date or not created <= due <= now:
                continue
            late = now > due + timedelta(hours=LATE_LIMIT_HOURS)
            row = _reminder(engine, course, day, "skipped" if late else "queued")
            if row.response or row.delivery not in SENDABLE:
                continue
            if late:
                if row.delivery == "queued":
                    _set(engine, row.id, delivery="skipped")
                continue
            if row.attempts >= MAX_SEND_ATTEMPTS:
                continue
            result = _deliver(engine, settings, row, person)
            counts[result] = counts.get(result, 0) + 1
    return counts


def next_due(engine: Engine, settings: Settings, now_utc: datetime) -> datetime | None:
    """When the next reminder is due, in UTC, looking up to a day ahead."""
    now = to_local(now_utc, settings.timezone)
    times = []
    for course, _ in _reachable(engine):
        if course_status(course, now.date()) not in ("Active", "Upcoming"):
            continue
        clock = datetime.strptime(course.dose_time, "%H:%M").time()
        for day in (now.date(), now.date() + timedelta(days=1)):
            due = datetime.combine(day, clock)
            if due > now and course.start_date <= day <= course.end_date:
                times.append(due)
    return to_utc(min(times), settings.timezone) if times else None


def send_now(
    engine: Engine, settings: Settings, course_id: int, now_utc: datetime | None = None
) -> str:
    """Send today's reminder for one course, ahead of or after its time."""
    today = to_local(now_utc or utc_now(), settings.timezone).date()
    for course, person in _reachable(engine):
        if course.id == course_id and course_status(course, today) == "Active":
            row = _reminder(engine, course, today)
            if row.delivery == "skipped":
                _set(engine, row.id, delivery="queued")
                row = _reminder(engine, course, today)
            return _deliver(engine, settings, row, person)
    return "not allowed"


def find(engine: Engine, token: str, today: date):
    """The reminder and patient name behind an email link, or None if it is no longer open."""
    with engine.connect() as con:
        row = con.execute(
            select(reminders, patients.c.name)
            .join(patients, patients.c.patient_id == reminders.c.patient_id)
            .where(reminders.c.token == token)
        ).first()
    if row is None or not row.due_date <= today <= row.due_date + timedelta(days=ANSWER_DAYS):
        return None
    return row


def answer(
    engine: Engine, token: str, today: date, *, response: str | None = None, mood: int | None = None
) -> bool:
    """Save an answer from the email link. Patients can correct it while the link is open."""
    if response not in (None, "taken", "not_taken") or mood not in (None, 1, 2, 3, 4, 5):
        raise ValueError("Unknown answer")
    row = find(engine, token, today)
    if row is None:
        return False
    given = {k: v for k, v in (("response", response), ("mood", mood)) if v is not None}
    now = utc_now()
    with engine.begin() as con:
        con.execute(insert(bronze_answers).values(reminder_id=row.id, received_at=now, **given))
        con.execute(
            update(reminders).where(reminders.c.id == row.id).values(responded_at=now, **given)
        )
    return True
