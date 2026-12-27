"""What a patient sees after tapping the link in the email."""

import streamlit as st

from tracker import jobs, reminders, ui
from tracker.metrics import MOOD_NAMES

FACES = {5: "😄", 4: "🙂", 3: "😐", 2: "🙁", 1: "😢"}
MOODS = {n: f"{FACES[n]} {name}" for n, name in MOOD_NAMES.items()}

st.html("""<style>
.stButton button {min-height: 4.5rem;}
.stButton button p {font-size: 1.5rem;}
.stMarkdown p {font-size: 1.35rem;}
</style>""")

engine, today = ui.get_engine(), ui.today()
token = st.query_params.get("checkin", "")
row = reminders.find(engine, token, today)

if row is None:
    st.title("This link is no longer open")
    st.write("Please use the link in your newest email, or call your nurse.")
    st.stop()


def save(**values):
    reminders.answer(engine, token, ui.today(), **values)
    jobs.update_dashboard(engine, ui.settings())  # the nurse sees it right away


def change():
    st.session_state.change = True


def save_response(value: str):
    st.session_state.change = False
    save(response=value)


day = "today" if row.due_date == today else "yesterday"
st.title(f"Hello {row.name.split()[0]}")

if not row.response or st.session_state.get("change"):
    st.write(f"Did you take your **{row.medication}** {day} at {row.dose_time}?")
    st.button("✅ Yes, I took it", width="stretch", on_click=save_response, args=("taken",))
    st.button("❌ No, I did not", width="stretch", on_click=save_response, args=("not_taken",))
elif not row.mood:
    st.write(f"How did you feel {day}?" if day == "yesterday" else "How do you feel today?")
    for value, label in MOODS.items():
        st.button(label, width="stretch", key=f"mood{value}", on_click=save, kwargs={"mood": value})
else:
    st.success("Thank you. Your nurse can see your answers.")
    said = "You took" if row.response == "taken" else "You did not take"
    st.write(f"{said} your **{row.medication}** {day}. You feel: {MOODS[row.mood]}")

if row.response and not st.session_state.get("change"):
    if row.response == "not_taken":
        st.info(
            "If you are not sure what to do about this dose, ask your nurse or caregiver "
            "before you take it."
        )
    st.button("Change my answer", type="tertiary", on_click=change)
