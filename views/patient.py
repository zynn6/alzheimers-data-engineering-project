from datetime import date, time

import streamlit as st
from sqlalchemy import select

from tracker import care, jobs, reminders, ui
from tracker.db import courses, patients, silver_doses, table
from tracker.metrics import MOOD_NAMES

engine, today = ui.get_engine(), ui.today()
st.title("Patient")

with engine.connect() as con:
    people = {
        p.patient_id: p
        for p in con.execute(
            select(patients).order_by(patients.c.diagnosis != care.ALZHEIMER, patients.c.name)
        )
    }
ids = list(people)
chosen = st.session_state.get("patient_id")
pid = st.selectbox(
    "Patient",
    ids,
    index=ids.index(chosen) if chosen in people else 0,
    format_func=lambda i: f"{people[i].name} ({i})",
)
st.session_state.patient_id = pid
person = people[pid]
with engine.connect() as con:
    mine = con.execute(
        select(courses).where(courses.c.patient_id == pid).order_by(courses.c.id.desc())
    ).all()

facts = st.columns(4)
for spot, label, value in zip(
    facts,
    ["Age", "Diagnosis", "Risk", "Consent to emails"],
    [
        person.age or "Unknown",
        person.diagnosis,
        person.risk,
        {True: "Yes", False: "No", None: "Unknown"}[person.consent],
    ],
):
    spot.metric(label, str(value), border=True)

why = care.blockers(person, mine, today)
if why:
    st.warning(
        "Reminders are off: " + ", ".join(why).lower().replace("alzheimer", "Alzheimer") + "."
    )
else:
    st.success("Reminders are on.")

left, right = st.columns(2)
with left.form(f"contact{pid}"):
    st.subheader("Contact")
    name = st.text_input("Name", person.name)
    email = st.text_input("Email for reminders", person.email or "")
    consent = st.checkbox(
        "The patient or their guardian agreed to these emails", bool(person.consent)
    )
    if st.form_submit_button("Save contact"):
        try:
            care.save_contact(engine, pid, name, email, consent)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.toast("Contact saved")
            st.rerun()

last = mine[0] if mine else None
with right.form(f"course{pid}", enter_to_submit=False):
    st.subheader("New medication course")
    medication = st.text_input("Medication", (last.medication if last else "") or "")
    first, second, third = st.columns([3, 4, 3])
    dose = first.time_input(
        "Time", time.fromisoformat((last and last.dose_time) or "08:00"), step=60
    )
    start = second.date_input("First day", today, min_value=today)
    days = third.number_input("Days", 1, 730, 30)
    if st.form_submit_button("Start course", type="primary"):
        try:
            care.add_course(engine, pid, medication, dose, start, int(days), today)
        except ValueError as exc:
            st.error(str(exc))
        else:
            passed = start == today and dose < ui.local_now().time().replace(
                second=0, microsecond=0
            )
            st.toast(
                "Course saved. Today's time has passed, so the first reminder goes out tomorrow."
                if passed
                else f"Course saved. Reminders go out at {dose:%H:%M}."
            )
            st.rerun()

st.subheader("Courses")
st.caption("Reminders end after the last day, or at once when you press Stop.")
if not mine:
    st.write("No courses yet.")
RESULTS = {
    "sent": "Reminder sent",
    "failed": "The email could not be sent",
    "preview": "Email is not set up yet, so nothing was sent",
    "unchanged": "Today's reminder was already sent or answered",
    "not allowed": "This patient cannot get reminders yet",
}
for course in mine:
    status = care.course_status(course, today)

    def show(value):
        return f"{value:%d %b %Y}" if isinstance(value, date) else "not set"

    with st.container(border=True):
        info, send, stop = st.columns([5, 2, 1], vertical_alignment="center")
        info.markdown(
            f"**{course.medication or 'Medication not set'}** at "
            f"{course.dose_time or 'no set time'}, {show(course.start_date)} to "
            f"{show(course.end_date)}  \n{status}, set by {course.source}"
        )
        if (
            status == "Active"
            and not why
            and send.button("Send today's reminder now", key=f"send{course.id}")
        ):
            st.toast(RESULTS[reminders.send_now(engine, ui.settings(), course.id)])
            jobs.update_dashboard(engine, ui.settings())
        if status in ("Active", "Upcoming") and stop.button("Stop", key=f"stop{course.id}"):
            care.stop_course(engine, course.id)
            st.rerun()

st.subheader("Daily answers")
log = table(engine, silver_doses)
log = log[log["patient_id"] == pid].sort_values(["due_date", "dose_time"], ascending=False)
if log.empty:
    st.write("No reminders yet.")
else:
    log["feeling"] = log["mood"].map(MOOD_NAMES).fillna("")
    log["email"] = log["delivery"].map(ui.DELIVERY)
    st.dataframe(
        log,
        hide_index=True,
        width="stretch",
        column_order=["due_date", "medication", "dose_time", "outcome", "feeling", "email"],
        column_config={
            "due_date": st.column_config.DateColumn("Day"),
            "medication": "Medication",
            "dose_time": "Time",
            "outcome": "Answer",
            "feeling": "Feeling",
            "email": "Email",
        },
    )
