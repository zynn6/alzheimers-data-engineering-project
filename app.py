"""Entry point: streamlit run app.py"""

import streamlit as st

from tracker import auth, ui

token = st.query_params.get("checkin")
st.set_page_config(
    page_title="Daily check-in" if token else "Alzheimer's care tracker",
    page_icon=":material/medication:",
    layout="centered" if token else "wide",
)

ui.get_engine()
ui.start_reminder_loop()

if token:
    # Patients arriving from an email see only their own check-in.
    st.navigation([st.Page("views/checkin.py", title="Daily check-in")], position="hidden").run()
elif not auth.signed_in():
    st.navigation([st.Page("views/login.py", title="Sign in")], position="hidden").run()
else:
    st.sidebar.button("Sign out", on_click=auth.sign_out)
    st.navigation(
        [
            st.Page("views/today.py", title="Today", icon=":material/today:", default=True),
            st.Page("views/patient.py", title="Patient", icon=":material/person:"),
            st.Page("views/graphs.py", title="Graphs", icon=":material/bar_chart:"),
            st.Page("views/report.py", title="Weekly report", icon=":material/description:"),
            st.Page("views/reminders.py", title="Reminders", icon=":material/mail:"),
            st.Page("views/pipelines.py", title="Data pipelines", icon=":material/account_tree:"),
        ]
    ).run()
