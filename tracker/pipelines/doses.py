"""Turns reminders and patients' answers into the tables the dashboard reads.

bronze_answers   every tap on the check-in page, exactly as received
silver_doses     one clean row per dose, with its final outcome
gold_patient_days  totals per patient and day, for the graphs and the report

The tables are rebuilt from the start each time, so running it twice gives the
same result and a rule changed here also applies to old doses.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import Engine, delete, func, insert, select

from ..config import ANSWER_DAYS, to_local
from ..db import bronze_answers, gold_patient_days, pipeline_runs, reminders, silver_doses, table
from .runner import Context, run

NAME = "Daily answers"
TAKEN, NOT_TAKEN, NO_ANSWER = "Taken", "Not taken", "No answer"
WAITING, NOT_REACHED = "Waiting for answer", "Email problem"
NOT_SENT = "Not sent yet"
# Column in gold_patient_days for each outcome.
OUTCOME_COLUMNS = {
    TAKEN: "taken",
    NOT_TAKEN: "not_taken",
    NO_ANSWER: "no_answer",
    WAITING: "waiting",
    NOT_REACHED: "not_reached",
    NOT_SENT: "not_sent",
}
MOOD_COLUMNS = {n: f"mood_{n}" for n in range(1, 6)}


def extract(_: pd.DataFrame | None, ctx: Context) -> pd.DataFrame:
    df = table(ctx.engine, bronze_answers)
    ctx.detail = f"Read {len(df)} answers as received"
    return df


def validate(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    due = table(ctx.engine, reminders).set_index("id")["due_date"].to_dict()
    keep = []
    for row in df.itertuples():
        day, problem = due.get(row.reminder_id), None
        mood_ok = pd.isna(row.mood) or row.mood in MOOD_COLUMNS
        if day is None:
            problem = "Answer to an unknown reminder"
        elif row.response not in ("taken", "not_taken") and pd.notna(row.response) or not mood_ok:
            problem = "Answer with an unknown value"
        elif (
            not day
            <= to_local(row.received_at, ctx.options["timezone"]).date()
            <= (day + timedelta(days=ANSWER_DAYS))
        ):
            problem = "Answer outside the days it was open"
        if problem:
            ctx.issue(None, "answer", f"{problem} (answer {row.id})", "Left out")
        keep.append(problem is None)
    out = df[pd.Series(keep, index=df.index, dtype=bool)]
    ctx.detail = f"{len(df) - len(out)} answers rejected"
    return out


def merge_corrections(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    # Patients answer in two taps and may change their mind: the last value wins.
    out = (
        df.sort_values("id")
        .groupby("reminder_id")[["response", "mood", "received_at"]]
        .last()
        .reset_index()
    )
    ctx.detail = f"{len(df)} taps combined into {len(out)} answered doses"
    return out


def join_doses(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    sent = table(ctx.engine, reminders)[
        ["id", "patient_id", "course_id", "medication", "due_date", "dose_time", "delivery"]
    ]
    out = sent.rename(columns={"id": "reminder_id"}).merge(df, on="reminder_id", how="left")
    out["outcome"] = [outcome(row, ctx.options["today"]) for row in out.itertuples()]
    ctx.detail = f"{len(out)} doses, {len(df)} of them answered"
    return out


def outcome(row, today: date) -> str:
    """The final word on one dose. An answer counts however the email went."""
    if row.response == "taken":
        return TAKEN
    if row.response == "not_taken":
        return NOT_TAKEN
    if row.delivery == "sent":
        return NO_ANSWER if row.due_date < today else WAITING
    return NOT_SENT if row.delivery in ("queued", "preview") else NOT_REACHED


def check(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    if df["reminder_id"].duplicated().any():
        raise ValueError("A dose appears twice")
    if not df["outcome"].isin(OUTCOME_COLUMNS).all():
        raise ValueError("A dose has an unknown outcome")
    unreached = df[df["outcome"] == NOT_REACHED]
    for row in unreached.itertuples():
        ctx.issue(
            row.patient_id,
            "email",
            f"No reminder arrived for {row.due_date} {row.dose_time}",
            "Not counted against the patient",
            True,
        )
    ctx.detail = f"One row per dose, {len(unreached)} without a delivered email"
    return df


def load(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    days = summarise(df)
    clean = df.drop(columns="received_at").astype(object)
    clean = clean.where(clean.notna(), None)
    with ctx.engine.begin() as con:
        for target, rows in ((silver_doses, clean), (gold_patient_days, days)):
            con.execute(delete(target))
            if len(rows):
                con.execute(insert(target), rows.to_dict("records"))
    ctx.detail = f"{len(df)} doses and {len(days)} patient days saved"
    return df


def summarise(df: pd.DataFrame) -> pd.DataFrame:
    """Silver to gold: one row per patient and day."""
    flags = pd.DataFrame({"patient_id": df["patient_id"], "day": df["due_date"]})
    for label, column in OUTCOME_COLUMNS.items():
        flags[column] = (df["outcome"] == label).astype(int)
    for value, column in MOOD_COLUMNS.items():
        flags[column] = (df["mood"] == value).astype(int)
    return flags.groupby(["patient_id", "day"], as_index=False).sum()


STEPS = [
    ("Extract", extract),
    ("Validate", validate),
    ("Merge corrections", merge_corrections),
    ("Join doses", join_doses),
    ("Quality check", check),
    ("Load", load),
]


def refresh(engine: Engine, today: date, timezone: str, force: bool = False) -> int | None:
    """Run the pipeline if a reminder, an answer or the date changed since the last run."""
    with engine.connect() as con:
        parts = [today, con.execute(select(func.count(), func.max(bronze_answers.c.id))).one()]
        parts += con.execute(
            select(reminders.c.delivery, func.count())
            .group_by(reminders.c.delivery)
            .order_by(reminders.c.delivery)
        ).all()
        fingerprint = " ".join(str(tuple(p)) if not isinstance(p, date) else str(p) for p in parts)
        last = con.execute(
            select(pipeline_runs.c.fingerprint)
            .where(pipeline_runs.c.pipeline == NAME, pipeline_runs.c.status == "ok")
            .order_by(pipeline_runs.c.finished_at.desc(), pipeline_runs.c.id.desc())
            .limit(1)
        ).scalar()
    if fingerprint == last and not force:
        return None
    return run(engine, NAME, STEPS, fingerprint, today=today, timezone=timezone)
