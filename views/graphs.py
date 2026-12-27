from datetime import timedelta

import streamlit as st

from tracker import charts, metrics, ui
from tracker.config import COOPERATING_FROM
from tracker.pipelines.doses import MOOD_COLUMNS

engine, today = ui.get_engine(), ui.today()
st.title("Graphs")

PERIODS = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}
period = (
    st.segmented_control("Period", PERIODS, default="Last 30 days", label_visibility="collapsed")
    or "Last 30 days"
)
df = metrics.patient_days(engine, today - timedelta(days=PERIODS[period] - 1), today)
if not df["counted"].sum():
    st.info("No answers in this period yet. Graphs appear once patients answer their emails.")
    st.stop()
people = metrics.by_patient(df)
total = df["counted"].sum()

tiles = st.columns(4)
tiles[0].metric(
    "Cooperating patients",
    f"{(people['group'] == 'Cooperating').sum()} of {len(people)}",
    border=True,
)
tiles[1].metric("Doses taken", f"{df['taken'].sum() / total:.0%}", border=True)
tiles[2].metric(
    "Reminders answered", f"{(df['taken'] + df['not_taken']).sum() / total:.0%}", border=True
)
moods = df[list(MOOD_COLUMNS.values())].sum()
mood = metrics.average_mood(moods.to_frame().T).iloc[0]
tiles[3].metric(
    "Average feeling", "No answers" if mood != mood else f"{mood:.1f} of 5", border=True
)

left, right = st.columns(2, gap="large")
with left:
    st.subheader("How many patients cooperate")
    st.altair_chart(charts.cooperation(people), width="stretch", theme=None)
    st.caption(
        f"Cooperating means at least {COOPERATING_FROM:.0%} of doses confirmed as taken. "
        "Not cooperating means none were."
    )
with right:
    st.subheader("How patients feel")
    st.altair_chart(charts.moods(df), width="stretch", theme=None)
    st.caption("Number of answers to the question in the daily email.")

st.subheader("Doses by day")
st.altair_chart(charts.daily_outcomes(df), width="stretch", theme=None)

if moods.sum():
    st.subheader("Average feeling by day")
    st.altair_chart(charts.mood_trend(df), width="stretch", theme=None)

st.subheader("Doses taken by patient")
st.altair_chart(charts.patient_shares(people), width="stretch", theme=None)

with st.expander("Show the numbers"):
    st.dataframe(
        people,
        hide_index=True,
        width="stretch",
        column_order=["name", "group", "counted", "answered", "taken", "share", "mood"],
        column_config={
            "name": "Patient",
            "group": "Group",
            "counted": "Reminders",
            "answered": "Answered",
            "taken": "Taken",
            "share": st.column_config.NumberColumn("Share taken", format="percent"),
            "mood": st.column_config.NumberColumn("Average feeling", format="%.1f"),
        },
    )
