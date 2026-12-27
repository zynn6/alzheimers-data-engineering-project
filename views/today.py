import streamlit as st

from tracker import care, ui
from tracker.metrics import MOODS

engine, today = ui.get_engine(), ui.today()
st.title("Today")
st.caption(f"{today:%A %d %B %Y}. Times are in {ui.settings().timezone}.")

everyone = care.overview(engine, today)
who = st.segmented_control("Show", ["Alzheimer's patients", "All patients"],
                           default="Alzheimer's patients", label_visibility="collapsed")
df = everyone if who == "All patients" else everyone[everyone["diagnosis"] == care.ALZHEIMER]
df = df.reset_index(drop=True)

tiles = st.columns(5)
tiles[0].metric("Patients", len(df), border=True)
for tile, label in zip(tiles[1:], ["Taken", "Not taken", "Waiting for answer", "Email problem"]):
    tile.metric(label, int((df["today"] == label).sum()), border=True)

if not df["medication"].astype(bool).any():
    st.info("No patient here has a course running today. The courses in the hospital file ended in "
            "2025, so open a patient and set a new course to start their reminders.")

view = df.assign(today=df["today"].map(lambda s: f"{ui.OUTCOME_ICONS[s]} {s}"),
                 mood=df["mood"].map(lambda m: MOODS.get(m, "")),
                 blockers=df["blockers"].replace("", "On"))
picked = st.dataframe(
    view, hide_index=True, on_select="rerun", selection_mode="single-row", width="stretch",
    height=min(38 * (len(view) + 1), 640),
    column_order=["name", "age", "risk", "medication", "today", "mood", "course_ends", "blockers"],
    column_config={"name": "Patient", "age": st.column_config.NumberColumn("Age", format="%d"),
                   "risk": "Risk", "medication": "Medication today", "today": "Today",
                   "mood": "Feeling", "course_ends": st.column_config.DateColumn("Course ends"),
                   "blockers": "Reminders"})
st.caption("Select a row to open the patient.")
if picked.selection.rows:
    st.session_state.patient_id = int(df.at[picked.selection.rows[0], "patient_id"])
    st.switch_page("views/patient.py")
