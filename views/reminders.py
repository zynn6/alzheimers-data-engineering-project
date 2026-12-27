import streamlit as st
from sqlalchemy import select

from tracker import care, jobs, ui
from tracker.config import ALERT_AFTER_HOURS, LATE_LIMIT_HOURS
from tracker.db import frame, patients
from tracker.db import reminders as reminder_table

engine, today, settings = ui.get_engine(), ui.today(), ui.settings()
st.title("Reminders")

if not settings.email_ready:
    st.warning(
        "Email is not set up, so no reminder leaves the app. Add the SMTP settings from "
        "`.streamlit/secrets.toml.example` to start sending."
    )
elif settings.link_is_local:
    st.warning(
        "Emails are sent, but their links point to this computer. Set APP_URL to the app's "
        "public address so that patients can answer."
    )
else:
    st.success(f"Emails are sent from {settings.smtp_from}.")
st.caption(
    f"The app checks every minute while it is running. A reminder more than "
    f"{LATE_LIMIT_HOURS} hours late is not sent. Times are in {settings.timezone}."
)
if settings.nurse_email:
    st.caption(
        f"Alerts go to {settings.nurse_email} when a patient says no, does not answer within "
        f"{ALERT_AFTER_HOURS} hours, or a reminder could not be sent."
    )
else:
    st.info("Set NURSE_EMAIL to get an email when a dose is missed.")
if st.button("Check for due reminders now"):
    counts = jobs.check(engine, settings)
    st.toast(", ".join(f"{n} {k}" for k, n in counts.items()) or "Nothing is due")

st.subheader("Alzheimer's patients")
ready = care.overview(engine, today)
ready = ready[ready["diagnosis"] == care.ALZHEIMER]
ready["blockers"] = ready["blockers"].replace("", "On")
st.dataframe(
    ready,
    hide_index=True,
    width="stretch",
    column_order=["name", "medication", "course_ends", "blockers"],
    column_config={
        "name": "Patient",
        "medication": "Medication today",
        "course_ends": st.column_config.DateColumn("Course ends"),
        "blockers": "Reminders",
    },
)

st.subheader("Latest reminders")
log = frame(
    engine,
    select(reminder_table, patients.c.name)
    .join(patients, patients.c.patient_id == reminder_table.c.patient_id)
    .order_by(reminder_table.c.due_date.desc(), reminder_table.c.dose_time.desc())
    .limit(200),
)
if log.empty:
    st.write("None yet.")
else:
    log["delivery"] = log["delivery"].map(ui.DELIVERY)
    log["response"] = log["response"].map({"taken": "Taken", "not_taken": "Not taken"}).fillna("")
    log["link"] = settings.app_url + "/?checkin=" + log["token"]
    st.dataframe(
        log,
        hide_index=True,
        width="stretch",
        column_order=[
            "due_date",
            "dose_time",
            "name",
            "medication",
            "delivery",
            "response",
            "link",
        ],
        column_config={
            "due_date": st.column_config.DateColumn("Day"),
            "dose_time": "Time",
            "name": "Patient",
            "medication": "Medication",
            "delivery": "Email",
            "response": "Answer",
            "link": st.column_config.LinkColumn("Check-in page", display_text="Open"),
        },
    )
