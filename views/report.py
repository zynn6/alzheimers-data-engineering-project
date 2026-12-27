from datetime import timedelta

import streamlit as st

from tracker import report, ui

engine, today = ui.get_engine(), ui.today()
st.title("Weekly report")
this_monday = today - timedelta(days=today.weekday())
monday = st.selectbox(
    "Week",
    [this_monday - timedelta(weeks=n) for n in range(12)],
    format_func=lambda d: f"{d:%d %b %Y} to {d + timedelta(days=6):%d %b %Y}",
)
df = report.weekly(engine, monday)
if df.empty:
    st.info("No reminders in this week.")
    st.stop()
st.dataframe(
    df,
    hide_index=True,
    width="stretch",
    column_config={
        "Share taken": st.column_config.NumberColumn(format="percent"),
        "Average feeling": st.column_config.NumberColumn("Average feeling (1 to 5)", format="%.1f"),
    },
)
st.download_button(
    "Download for Excel (CSV)",
    report.to_csv(df),
    f"weekly-report-{monday}.csv",
    "text/csv",
    type="primary",
)
