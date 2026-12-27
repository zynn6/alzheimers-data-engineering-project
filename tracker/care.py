"""What the nurse does: patient contact details and medication courses."""

from __future__ import annotations

from datetime import date, time, timedelta

import pandas as pd
from sqlalchemy import Engine, insert, select, update

from .config import utc_now
from .db import courses, patients, silver_doses
from .pipelines import doses
from .pipelines.patients import valid_email

ALZHEIMER = "Alzheimer"


def save_contact(engine: Engine, patient_id: int, name: str, email: str, consent: bool) -> None:
    name, email = " ".join(name.split()), email.strip().lower()
    if not name:
        raise ValueError("Enter the patient's name.")
    if email and not valid_email(email):
        raise ValueError("That email address does not look right.")
    with engine.begin() as con:
        con.execute(
            update(patients)
            .where(patients.c.patient_id == patient_id)
            .values(name=name, email=email or None, consent=consent)
        )


def add_course(
    engine: Engine,
    patient_id: int,
    medication: str,
    dose_time: time,
    start: date,
    days: int,
    today: date,
) -> int:
    medication = " ".join(medication.split())
    if not medication:
        raise ValueError("Enter the medication name.")
    if days < 1:
        raise ValueError("The course must last at least one day.")
    end, clock = start + timedelta(days=days - 1), dose_time.strftime("%H:%M")
    if end < today:
        raise ValueError("This course would already be over.")
    with engine.begin() as con:
        same = con.execute(
            select(courses).where(
                courses.c.patient_id == patient_id,
                courses.c.stopped.is_(False),
                courses.c.dose_time == clock,
                courses.c.start_date <= end,
                courses.c.end_date >= start,
            )
        ).all()
        if any((c.medication or "").lower() == medication.lower() for c in same):
            raise ValueError(
                f"{medication} at {clock} is already set for some of these days. "
                "Stop that course first."
            )
        return con.execute(
            insert(courses).values(
                patient_id=patient_id,
                medication=medication,
                dose_time=clock,
                start_date=start,
                end_date=end,
                source="nurse",
                stopped=False,
                created_at=utc_now(),
            )
        ).inserted_primary_key[0]


def stop_course(engine: Engine, course_id: int) -> None:
    with engine.begin() as con:
        con.execute(update(courses).where(courses.c.id == course_id).values(stopped=True))


def course_status(course, today: date) -> str:
    if course.stopped:
        return "Stopped"
    if not (course.medication and course.dose_time and course.start_date and course.end_date):
        return "Incomplete"
    if today < course.start_date:
        return "Upcoming"
    return "Finished" if today > course.end_date else "Active"


def blockers(patient, patient_courses: list, today: date) -> list[str]:
    """Why a patient gets no reminders. An empty list means reminders are on."""
    out = []
    if patient.diagnosis != ALZHEIMER:
        return ["Not an Alzheimer's patient"]
    if not patient.email:
        out.append("No email address")
    if not patient.consent:
        out.append("No consent")
    if not any(course_status(c, today) in ("Active", "Upcoming") for c in patient_courses):
        out.append("No current course")
    return out


def overview(engine: Engine, today: date) -> pd.DataFrame:
    """One row per patient with today's doses and what blocks their reminders."""
    with engine.connect() as con:
        people = con.execute(select(patients).order_by(patients.c.patient_id)).all()
        all_courses = con.execute(select(courses).order_by(courses.c.id)).all()
        todays = con.execute(
            select(silver_doses)
            .where(silver_doses.c.due_date == today)
            .order_by(silver_doses.c.reminder_id)
        ).all()
    rows = []
    for p in people:
        mine = [c for c in all_courses if c.patient_id == p.patient_id]
        active = [c for c in mine if course_status(c, today) == "Active"]
        ids = {c.id for c in active}
        # A stopped course still counts today if its reminder already went out.
        now = [
            r
            for r in todays
            if r.patient_id == p.patient_id
            and (r.course_id in ids or r.response or r.delivery == "sent")
        ]
        moods = [r.mood for r in now if r.mood]
        rows.append(
            {
                "patient_id": p.patient_id,
                "name": p.name,
                "age": p.age,
                "risk": p.risk,
                "diagnosis": p.diagnosis,
                "medication": ", ".join(f"{c.medication} {c.dose_time}" for c in active),
                "today": today_status(now, bool(active)),
                "mood": moods[-1] if moods else None,
                "course_ends": max((c.end_date for c in active), default=None),
                "blockers": ", ".join(blockers(p, mine, today)),
            }
        )
    return pd.DataFrame(rows)


def today_status(todays: list, has_course: bool) -> str:
    """The state that most needs the nurse wins when there are several doses."""
    outcomes = {dose.outcome for dose in todays}
    for state in (doses.NOT_TAKEN, doses.NOT_REACHED, doses.WAITING, doses.TAKEN):
        if state in outcomes:
            return state
    return doses.NOT_SENT if has_course else "No course today"
