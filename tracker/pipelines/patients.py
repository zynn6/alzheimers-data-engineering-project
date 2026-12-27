"""Cleans the hospital file: extract, validate, standardise, merge, complete, check, load.

Rules that matter for patient safety:
* Nothing clinical is guessed. A missing age, consent or end date stays missing
  and is listed for the nurse. A value is filled only from the same patient's
  own record.
* A failed run changes no patient data: loading is one transaction.
* Loading again never overwrites what a nurse entered (email, consent, courses).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, insert, select, update

from ..config import SOURCE_CSV, utc_now
from ..db import bronze_patients, courses, patients, reminders
from .runner import Context, run

NAME = "Hospital file"

COLUMNS = [
    "patient_id",
    "patient_name",
    "age",
    "diagnosis",
    "medication_name",
    "medication_time",
    "medication_start_datetime",
    "medication_end_date",
    "risk_level",
    "consent_given",
    "email_provided",
]
MISSING = {"", "none", "nan", "null", "n/a", "na", "no email"}
EMAIL = re.compile(r"[^@\s,;<>\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def valid_email(value: str) -> bool:
    return len(value) <= 254 and bool(EMAIL.fullmatch(value))


def extract(_: pd.DataFrame | None, ctx: Context) -> pd.DataFrame:
    # Read as plain text: pandas would otherwise turn the diagnosis "None"
    # (no diagnosis) into a missing value, which means something different.
    source = ctx.options["source"]
    df = pd.read_csv(source, dtype=str, keep_default_na=False)
    if ctx.engine is not None:  # keep every row exactly as it arrived
        rows = [
            {"run_id": ctx.run_id, "line": n, "content": json.dumps(row, ensure_ascii=False)}
            for n, row in enumerate(df.to_dict("records"), 2)
        ]
        with ctx.engine.begin() as con:
            if rows:
                con.execute(insert(bronze_patients), rows)
    ctx.detail = f"Read {len(df)} rows from {source.name} and kept an untouched copy"
    return df


def validate(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    absent = [c for c in COLUMNS if c not in df.columns]
    if absent:
        raise ValueError(f"The file is missing these columns: {', '.join(absent)}")
    ids = df["patient_id"].str.strip()
    good = ids.str.fullmatch(r"\d{1,9}(\.0)?")
    for line, value in ids[~good].items():
        ctx.issue(
            None,
            "patient_id",
            f"Line {line + 2} has the invalid patient ID '{value}'",
            "Row left out",
            True,
        )
    if not good.any():
        raise ValueError("The file has no rows with a valid patient ID")
    ctx.detail = f"All {len(COLUMNS)} columns present, {int((~good).sum())} rows rejected"
    return df.loc[good, COLUMNS].reset_index(drop=True)


def _dates(raw: pd.Series) -> pd.Series:
    text = raw.str.replace("/", "-", regex=False)
    return pd.to_datetime(text, format="ISO8601", errors="coerce")


def standardise(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    text = df.apply(lambda col: col.str.strip().str.replace(r"\s+", " ", regex=True))
    known = text.mask(text.apply(lambda col: col.str.lower().isin(MISSING)))

    out = pd.DataFrame(index=df.index)
    out["patient_id"] = text["patient_id"].astype(float).astype(int)
    out["name"] = known["patient_name"]
    out["age"] = pd.to_numeric(known["age"], errors="coerce")
    out["diagnosis"] = (
        known["diagnosis"]
        .str.capitalize()
        .mask(text["diagnosis"].str.lower() == "none", "No diagnosis")
    )
    out["diagnosis"] = out["diagnosis"].replace(
        {"Alzheimers": "Alzheimer", "Alzheimer's": "Alzheimer"}
    )
    out["medication"] = known["medication_name"]
    clock = pd.to_datetime(known["medication_time"], format="%H:%M", errors="coerce")
    out["dose_time"] = clock.dt.strftime("%H:%M")
    out["start"] = _dates(known["medication_start_datetime"])
    out["end"] = _dates(known["medication_end_date"])
    out["risk"] = known["risk_level"].str.capitalize()
    out["risk"] = out["risk"].where(out["risk"].isin(["Low", "Medium", "High"]))
    out["consent"] = (
        known["consent_given"]
        .str.lower()
        .map({"true": True, "yes": True, "false": False, "no": False})
        .astype(object)
    )
    out["email"] = known["email_provided"].str.lower()

    unreadable = {
        "age": "age",
        "dose_time": "medication_time",
        "start": "medication_start_datetime",
        "end": "medication_end_date",
        "risk": "risk_level",
        "consent": "consent_given",
    }
    for new, old in unreadable.items():
        for i in out.index[known[old].notna() & out[new].isna()]:
            ctx.issue(
                out.at[i, "patient_id"],
                new,
                f"Unreadable value '{known.at[i, old]}'",
                "Treated as missing",
            )
    for i in out.index[~out["age"].between(0, 120) & out["age"].notna()]:
        ctx.issue(
            out.at[i, "patient_id"],
            "age",
            f"Impossible age {out.at[i, 'age']:g}",
            "Treated as missing",
        )
        out.at[i, "age"] = float("nan")
    for i in out.index[out["email"].notna()]:
        if not valid_email(out.at[i, "email"]):
            ctx.issue(
                out.at[i, "patient_id"], "email", "Invalid email address", "Treated as missing"
            )
            out.at[i, "email"] = None
    slashes = int(known["medication_start_datetime"].str.contains("/", na=False).sum())
    ctx.detail = f"Types and dates aligned, {slashes} dates in another format converted"
    return out


def merge_duplicates(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    rows = []
    for patient_id, group in df.groupby("patient_id", sort=True):
        merged = {"patient_id": patient_id}
        filled = []
        for col in df.columns.drop("patient_id"):
            values = group[col].dropna()
            merged[col] = values.iloc[0] if len(values) else None
            if col == "consent" and False in values.values:
                merged[col] = False  # any refusal counts
            if 0 < len(values) < len(group):
                filled.append(col)
            if values.nunique() > 1:
                ctx.issue(
                    patient_id,
                    col,
                    "Duplicate rows disagree: " + " / ".join(map(str, values.unique())),
                    f"Kept {merged[col]}",
                    True,
                )
        if len(group) > 1:
            how = f", completing {', '.join(filled)}" if filled else ""
            ctx.issue(
                patient_id,
                "row",
                f"{len(group)} rows for the same patient",
                f"Merged into one{how}",
            )
        rows.append(merged)
    out = pd.DataFrame(rows, columns=df.columns)
    ctx.detail = f"{len(df) - len(out)} duplicate rows merged"
    return out


def complete(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    out = df.copy()
    count = 0
    for i in out.index[out["dose_time"].isna() & out["start"].notna()]:
        value = pd.Timestamp(out.at[i, "start"]).strftime("%H:%M")
        if value == "00:00":  # a date without a time says nothing about the dose
            continue
        out.at[i, "dose_time"] = value
        ctx.issue(
            out.at[i, "patient_id"],
            "dose_time",
            "Missing dose time",
            f"Taken from the start of the course, {value}",
        )
        count += 1
    ctx.detail = f"{count} dose times recovered from the course start"
    return out


def check(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    out = df.copy()
    before = len(ctx.issues)
    asks = {
        "name": "Shown as 'Patient' and the ID",
        "age": "Left empty",
        "diagnosis": "Marked Unknown, no reminders until the file is corrected",
        "medication": "Left empty",
        "dose_time": "Left empty",
        "start": "Left empty",
        "end": "Course stays off until a nurse sets its length",
        "risk": "Marked Unknown",
        "consent": "Treated as no consent, no emails",
    }
    for col, action in asks.items():
        for i in out.index[out[col].isna()]:
            ctx.issue(out.at[i, "patient_id"], col, "Missing", action, True)
    for i in out.index[out["start"].notna() & out["end"].notna()]:
        if pd.Timestamp(out.at[i, "end"]) < pd.Timestamp(out.at[i, "start"]).normalize():
            ctx.issue(
                out.at[i, "patient_id"],
                "end",
                "Course ends before it starts",
                "End date removed",
                True,
            )
            out.at[i, "end"] = None
    if out["email"].isna().any():
        ctx.issue(
            None,
            "email",
            f"{int(out['email'].isna().sum())} patients have no email address",
            "Reminders wait until a nurse adds one",
            True,
        )
    out["name"] = out["name"].fillna("Patient " + out["patient_id"].astype(str))
    out["diagnosis"] = out["diagnosis"].fillna("Unknown")
    out["risk"] = out["risk"].fillna("Unknown")
    if out["patient_id"].duplicated().any():
        raise ValueError("Patient IDs are not unique after merging")
    ctx.detail = f"{len(ctx.issues) - before} gaps recorded"
    return out


def load(df: pd.DataFrame, ctx: Context) -> pd.DataFrame:
    def plain(value):
        return None if value is None or pd.isna(value) else value

    def day(value):
        value = plain(value)
        return None if value is None else pd.Timestamp(value).date()

    added = 0
    with ctx.engine.begin() as con:
        known = {r.patient_id: r for r in con.execute(select(patients))}
        in_file = {
            r.patient_id: r
            for r in con.execute(select(courses).where(courses.c.source == "hospital file"))
        }
        used = set(con.execute(select(reminders.c.course_id).distinct()).scalars())
        for row in df.to_dict("records"):
            pid = int(row["patient_id"])
            age, consent = plain(row["age"]), plain(row["consent"])
            facts = {
                "name": row["name"],
                "age": None if age is None else int(age),
                "diagnosis": row["diagnosis"],
                "risk": row["risk"],
            }
            if pid in known:
                if facts["name"] == f"Patient {pid}":
                    del facts["name"]  # a nurse may have entered the real name
                con.execute(update(patients).where(patients.c.patient_id == pid).values(**facts))
            else:
                added += 1
                con.execute(
                    insert(patients).values(
                        patient_id=pid,
                        email=plain(row["email"]),
                        consent=None if consent is None else bool(consent),
                        **facts,
                    )
                )
            course = {
                "medication": plain(row["medication"]),
                "dose_time": plain(row["dose_time"]),
                "start_date": day(row["start"]),
                "end_date": day(row["end"]),
            }
            old = in_file.get(pid)
            if old is None:
                if any(course.values()):
                    con.execute(
                        insert(courses).values(
                            patient_id=pid,
                            source="hospital file",
                            stopped=False,
                            created_at=utc_now(),
                            **course,
                        )
                    )
            elif old.id not in used and not old.stopped:
                con.execute(update(courses).where(courses.c.id == old.id).values(**course))
    ctx.detail = f"{added} new patients, {len(df) - added} updated"
    return df


STEPS = [
    ("Extract", extract),
    ("Validate", validate),
    ("Standardise", standardise),
    ("Merge duplicates", merge_duplicates),
    ("Complete", complete),
    ("Quality check", check),
    ("Load", load),
]


def clean(source: Path = SOURCE_CSV) -> tuple[pd.DataFrame, Context]:
    """Run every step except Load without a database, for previews and tests."""
    ctx, df = Context(options={"source": Path(source)}), None
    for _, step in STEPS[:-1]:
        df = step(df, ctx)
    return df, ctx


def refresh(engine: Engine, source: Path = SOURCE_CSV) -> int:
    """Clean the hospital file and load it. Returns the run's ID."""
    return run(engine, NAME, STEPS, source=Path(source))
