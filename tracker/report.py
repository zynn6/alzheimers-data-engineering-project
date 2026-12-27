"""The weekly report: one line per patient, read from the gold table."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import Engine

from . import metrics
from .pipelines.doses import OUTCOME_COLUMNS


def weekly(engine: Engine, monday: date) -> pd.DataFrame:
    df = metrics.patient_days(engine, monday, monday + timedelta(days=6))
    totals = df.groupby(["patient_id", "name"], as_index=False).sum(numeric_only=True)
    people = metrics.by_patient(df).set_index("patient_id")
    out = pd.DataFrame({"Patient ID": totals["patient_id"], "Patient": totals["name"]})
    for outcome in metrics.COUNTED:
        out[outcome] = totals[OUTCOME_COLUMNS[outcome]]
    out["Still waiting"] = totals["waiting"]
    out["Email not sent"] = totals["not_reached"] + totals["not_sent"]
    out["Share taken"] = out["Patient ID"].map(people["share"])
    out["Average feeling"] = metrics.average_mood(totals)
    out["Group"] = out["Patient ID"].map(people["group"]).fillna("Nothing to count yet")
    return out.sort_values("Patient", ignore_index=True)


def to_csv(df: pd.DataFrame) -> bytes:
    out = df.copy()
    # A name starting with one of these would run as a formula in Excel.
    out["Patient"] = out["Patient"].str.replace(r"^([=+\-@])", r"'\1", regex=True)
    out["Share taken"] = out["Share taken"].map(lambda v: "" if pd.isna(v) else f"{v:.0%}")
    return out.to_csv(index=False, float_format="%.1f").encode("utf-8-sig")
