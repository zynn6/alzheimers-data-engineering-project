"""Fill a separate database with invented answers, to try the app or show it.

python scripts/seed_demo.py
DATABASE_URL=sqlite:///data/demo.db streamlit run app.py
"""

import random
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import insert, select, update

from tracker import care
from tracker.config import DEFAULT_TIMEZONE, ROOT, to_local, to_utc, utc_now
from tracker.db import bronze_answers, courses, make_engine, patients, reminders
from tracker.pipelines import doses
from tracker.pipelines import patients as hospital_file

path = ROOT / "data" / "demo.db"
path.parent.mkdir(exist_ok=True)
path.unlink(missing_ok=True)
engine = make_engine(f"sqlite:///{path}")
hospital_file.refresh(engine)
rng = random.Random(7)
today = to_local(utc_now(), DEFAULT_TIMEZONE).date()
habits = [0.97, 0.93, 0.9, 0.88, 0.95, 0.7, 0.55, 0.85, 0.3, 0]

with engine.begin() as con:
    people = con.execute(select(patients).where(patients.c.diagnosis == care.ALZHEIMER)).all()
    for person, habit in zip(people, habits):
        con.execute(
            update(patients)
            .where(patients.c.patient_id == person.patient_id)
            .values(email=f"patient{person.patient_id}@example.com", consent=True)
        )
        old = con.execute(select(courses).where(courses.c.patient_id == person.patient_id)).first()
        medication, clock = old.medication or "Donepezil", old.dose_time
        start = today - timedelta(days=29)
        course = con.execute(
            insert(courses).values(
                patient_id=person.patient_id,
                medication=medication,
                dose_time=clock,
                start_date=start,
                end_date=today + timedelta(days=30),
                source="nurse",
                stopped=False,
                created_at=utc_now() - timedelta(days=30),
            )
        ).inserted_primary_key[0]
        for n in range(30):
            day = start + timedelta(days=n)
            roll = rng.random()
            response = (
                "taken"
                if roll < habit
                else "not_taken"
                if roll < habit + (1 - habit) * 0.5
                else None
            )
            if habit == 0 or (day == today and rng.random() < 0.4):
                response = None
            mood = min(5, max(1, round(rng.gauss(2.4 + 1.6 * habit, 0.8)))) if response else None
            when = min(
                utc_now(), to_utc(datetime.fromisoformat(f"{day} {clock}"), DEFAULT_TIMEZONE)
            )
            reminder = con.execute(
                insert(reminders).values(
                    course_id=course,
                    patient_id=person.patient_id,
                    medication=medication,
                    due_date=day,
                    dose_time=clock,
                    token=secrets.token_urlsafe(32),
                    delivery="sent",
                    attempts=1,
                    sent_at=when,
                    response=response,
                    mood=mood,
                    responded_at=when if response else None,
                )
            ).inserted_primary_key[0]
            if response:
                con.execute(
                    insert(bronze_answers).values(
                        reminder_id=reminder, response=response, mood=mood, received_at=when
                    )
                )
doses.refresh(engine, today, DEFAULT_TIMEZONE)
print(f"Invented data written to {path}")
