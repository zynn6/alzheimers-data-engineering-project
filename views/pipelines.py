import pandas as pd
import streamlit as st

from tracker import ui
from tracker.config import SOURCE_CSV, to_local
from tracker.db import (
    bronze_answers,
    gold_patient_days,
    patients,
    pipeline_runs,
    pipeline_steps,
    quality_issues,
    silver_doses,
    table,
)
from tracker.pipelines import doses
from tracker.pipelines import patients as hospital_file

engine, zone = ui.get_engine(), ui.settings().timezone
st.title("Data pipelines")


def raw_file():
    return pd.read_csv(SOURCE_CSV, dtype=str, keep_default_na=False)


# To show another pipeline here, add it with its description, start and tables.
PIPELINES = {
    hospital_file.NAME: (
        f"Cleans {SOURCE_CSV.name} into patients and courses. Running it again keeps every email, "
        "consent and course that a nurse entered.",
        lambda: hospital_file.refresh(engine),
        {"Raw file": raw_file, "Clean patients": lambda: table(engine, patients)},
    ),
    doses.NAME: (
        "Turns reminders and patients' answers into the numbers on the other pages. It runs by "
        "itself whenever something changes.",
        lambda: doses.refresh(engine, ui.today(), zone, force=True),
        {
            "Raw answers": lambda: table(engine, bronze_answers),
            "Clean doses": lambda: table(engine, silver_doses),
            "Daily totals": lambda: table(engine, gold_patient_days),
        },
    ),
}
name = (
    st.segmented_control(
        "Pipeline", list(PIPELINES), default=hospital_file.NAME, label_visibility="collapsed"
    )
    or hospital_file.NAME
)
description, start, tables = PIPELINES[name]
st.caption(description)
if st.button("Run now", type="primary"):
    with st.spinner("Running"):
        start()

runs = table(engine, pipeline_runs).sort_values("id", ascending=False)
runs = runs[(runs["pipeline"] == name) & (runs["status"] != "running")]
if runs.empty:
    st.info("This pipeline has not run yet.")
    st.stop()
run = runs.iloc[0]
if run["status"] == "failed":
    st.error(f"The last run failed and changed nothing. {run['error']}")
issues = table(engine, quality_issues)
issues = issues[issues["run_id"] == run["id"]]
needs_nurse = issues["needs_nurse"].astype(bool)
tiles = st.columns(4)
for tile, label, value in zip(
    tiles,
    ["Rows in", "Rows out", "Handled automatically", "Needs a nurse"],
    [run["rows_in"], run["rows_out"], (~needs_nurse).sum(), needs_nurse.sum()],
):
    tile.metric(label, 0 if pd.isna(value) else int(value), border=True)

st.subheader("Steps")
steps = table(engine, pipeline_steps)
steps = steps[steps["run_id"] == run["id"]].copy()
steps["status"] = steps["status"].map({"ok": "Done", "failed": "Failed", "not run": "Not run"})
st.dataframe(
    steps,
    hide_index=True,
    width="stretch",
    column_order=["position", "name", "status", "rows_in", "rows_out", "detail"],
    column_config={
        "position": "Step",
        "name": "Name",
        "status": "Result",
        "rows_in": "Rows in",
        "rows_out": "Rows out",
        "detail": "What happened",
    },
)

st.subheader("Problems found")
only = st.toggle("Only what needs a nurse", True)
shown = issues[needs_nurse] if only else issues
if shown.empty:
    st.write("None.")
else:
    st.dataframe(
        shown,
        hide_index=True,
        width="stretch",
        column_order=["patient_id", "field", "issue", "action"],
        column_config={
            "patient_id": st.column_config.NumberColumn("Patient ID", format="%d"),
            "field": "Field",
            "issue": "Problem",
            "action": "What was done",
        },
    )

st.subheader("Data")
for tab, get_rows in zip(st.tabs(list(tables)), tables.values()):
    tab.dataframe(get_rows(), hide_index=True, width="stretch")

with st.expander("Earlier runs"):
    recent = runs.head(100).copy()
    recent["started_at"] = [
        to_local(t.to_pydatetime(), zone) for t in pd.to_datetime(recent["started_at"])
    ]
    st.dataframe(
        recent,
        hide_index=True,
        width="stretch",
        column_order=["id", "started_at", "status", "rows_in", "rows_out", "error"],
    )
