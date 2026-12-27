"""Numbers behind the graphs, all read from the gold table."""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import Engine, select

from .config import COOPERATING_FROM
from .db import frame, gold_patient_days, patients
from .pipelines.doses import MOOD_COLUMNS, NO_ANSWER, NOT_TAKEN, OUTCOME_COLUMNS, TAKEN

MOOD_NAMES = {5: "Very good", 4: "Good", 3: "Okay", 2: "Bad", 1: "Very bad"}
GROUPS = ["Cooperating", "Partly cooperating", "Not cooperating"]
# Outcomes that count for or against a patient. Doses still waiting for an answer
# and emails that never arrived are left out, so nobody is marked down for them.
COUNTED = [TAKEN, NOT_TAKEN, NO_ANSWER]


def patient_days(engine: Engine, start: date, end: date) -> pd.DataFrame:
    """Gold rows for these days with the patient's name and the number of counted doses."""
    df = frame(
        engine,
        select(gold_patient_days, patients.c.name)
        .join(patients, patients.c.patient_id == gold_patient_days.c.patient_id)
        .where(gold_patient_days.c.day.between(start, end))
        .order_by(gold_patient_days.c.day),
    )
    numbers = [*OUTCOME_COLUMNS.values(), *MOOD_COLUMNS.values()]
    df[numbers] = df[numbers].astype(int)  # an empty result has no number types
    df["counted"] = df[[OUTCOME_COLUMNS[o] for o in COUNTED]].sum(axis=1)
    return df


def average_mood(df: pd.DataFrame) -> pd.Series:
    """Average mood of each row of mood counts. Empty where nobody answered."""
    total = sum(df[column] * value for value, column in MOOD_COLUMNS.items())
    answers = df[list(MOOD_COLUMNS.values())].sum(axis=1)
    return total / answers.where(answers > 0)


def by_patient(df: pd.DataFrame) -> pd.DataFrame:
    """Totals, share of doses taken and cooperation group per patient."""
    out = df.groupby(["patient_id", "name"], as_index=False).sum(numeric_only=True)
    out = out[out["counted"] > 0].copy()
    out["answered"] = out["taken"] + out["not_taken"]
    out["share"] = out["taken"] / out["counted"]
    out["mood"] = average_mood(out)
    out["group"] = [
        GROUPS[0] if s >= COOPERATING_FROM else GROUPS[1] if s > 0 else GROUPS[2]
        for s in out["share"]
    ]
    return out.sort_values("share", ascending=False)
