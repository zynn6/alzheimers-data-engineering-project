"""Tables and connection. SQLite by default, Postgres when DATABASE_URL is set."""

from __future__ import annotations

import pandas as pd
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    inspect,
    select,
)

from .config import ROOT

meta = MetaData()

# --- Pipeline -----------------------------------------------------------
pipeline_runs = Table(
    "pipeline_runs",
    meta,
    Column("id", Integer, primary_key=True),
    Column("pipeline", String(40), nullable=False),
    Column("fingerprint", Text),  # state of the inputs, to skip runs with nothing new
    Column("started_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    Column("status", String(20), nullable=False),
    Column("rows_in", Integer),
    Column("rows_out", Integer),
    Column("error", Text),
)
pipeline_steps = Table(
    "pipeline_steps",
    meta,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("pipeline_runs.id"), nullable=False, index=True),
    Column("position", Integer, nullable=False),
    Column("name", String(60), nullable=False),
    Column("status", String(20), nullable=False),
    Column("rows_in", Integer),
    Column("rows_out", Integer),
    Column("seconds", Float),
    Column("detail", Text),
)
quality_issues = Table(
    "quality_issues",
    meta,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("pipeline_runs.id"), nullable=False, index=True),
    Column("patient_id", Integer),
    Column("field", String(60), nullable=False),
    Column("issue", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("needs_nurse", Boolean, nullable=False),
)

# --- Bronze: data exactly as it arrived, only ever added to -----------------
bronze_patients = Table(
    "bronze_patients",
    meta,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("pipeline_runs.id"), nullable=False, index=True),
    Column("line", Integer, nullable=False),
    Column("content", Text, nullable=False),  # the row as JSON
)
bronze_answers = Table(
    "bronze_answers",
    meta,
    Column("id", Integer, primary_key=True),
    Column("reminder_id", Integer, nullable=False, index=True),
    Column("response", String(20)),  # taken or not_taken
    Column("mood", Integer),  # 1 (very bad) to 5 (very good)
    Column("received_at", DateTime, nullable=False),
)

# --- Care: clean patients and courses, and the reminders being sent ---------
patients = Table(
    "patients",
    meta,
    Column("patient_id", Integer, primary_key=True, autoincrement=False),
    Column("name", String(200), nullable=False),
    Column("age", Integer),
    Column("diagnosis", String(100), nullable=False),
    Column("risk", String(20), nullable=False),
    # Filled by the pipeline once, then owned by the nurse.
    Column("consent", Boolean),
    Column("email", String(254)),
)
courses = Table(
    "courses",
    meta,
    Column("id", Integer, primary_key=True),
    Column("patient_id", ForeignKey("patients.patient_id"), nullable=False, index=True),
    Column("medication", String(100)),
    Column("dose_time", String(5)),
    Column("start_date", Date),
    Column("end_date", Date),
    Column("source", String(20), nullable=False),  # "hospital file" or "nurse"
    Column("stopped", Boolean, nullable=False, default=False),
    Column("created_at", DateTime, nullable=False),
)
reminders = Table(
    "reminders",
    meta,
    Column("id", Integer, primary_key=True),
    Column("course_id", ForeignKey("courses.id"), nullable=False),
    Column("patient_id", ForeignKey("patients.patient_id"), nullable=False, index=True),
    Column("medication", String(100), nullable=False),
    Column("due_date", Date, nullable=False, index=True),
    Column("dose_time", String(5), nullable=False),
    Column("token", String(64), nullable=False, unique=True),
    # queued, preview, sending, sent, failed or skipped
    Column("delivery", String(20), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("error", Text),
    Column("sent_at", DateTime),
    Column("response", String(20)),  # the latest answer, so alerts can act on it at once
    Column("mood", Integer),
    Column("responded_at", DateTime),
    Column("alerted_at", DateTime),  # when the nurse was told about a problem
    Column("alert_attempts", Integer),
    # One reminder per course per day, whatever process sends it.
    UniqueConstraint("course_id", "due_date"),
)


# --- Silver and gold: rebuilt by pipelines/doses.py, never edited by hand ----
silver_doses = Table(
    "silver_doses",
    meta,
    Column("reminder_id", Integer, primary_key=True, autoincrement=False),
    Column("patient_id", Integer, nullable=False, index=True),
    Column("course_id", Integer, nullable=False),
    Column("medication", String(100), nullable=False),
    Column("due_date", Date, nullable=False, index=True),
    Column("dose_time", String(5), nullable=False),
    Column("delivery", String(20), nullable=False),
    Column("response", String(20)),
    Column("mood", Integer),
    Column("outcome", String(30), nullable=False),
)
gold_patient_days = Table(
    "gold_patient_days",
    meta,
    Column("patient_id", Integer, primary_key=True, autoincrement=False),
    Column("day", Date, primary_key=True),
    *(
        Column(name, Integer, nullable=False)
        for name in (
            "taken",
            "not_taken",
            "no_answer",
            "waiting",
            "not_reached",
            "not_sent",
            "mood_1",
            "mood_2",
            "mood_3",
            "mood_4",
            "mood_5",
        )
    ),
)


def make_engine(url: str = "") -> Engine:
    if not url:
        folder = ROOT / "data"
        folder.mkdir(exist_ok=True)
        url = f"sqlite:///{folder / 'tracker.db'}"
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix) :]
    args = {"timeout": 30} if url.startswith("sqlite") else {}
    engine = create_engine(
        url, pool_pre_ping=True, connect_args=args, hide_parameters=True
    )  # keep patient data out of error logs
    meta.create_all(engine)
    _add_new_columns(engine)
    return engine


def _add_new_columns(engine: Engine) -> None:
    """Bring an older database up to date with columns added to the tables above.

    New columns must allow empty values, because existing rows have none.
    """
    seen = inspect(engine)
    for tbl in meta.sorted_tables:
        present = {c["name"] for c in seen.get_columns(tbl.name)}
        for col in tbl.columns:
            if col.name not in present:
                kind = col.type.compile(engine.dialect)
                with engine.begin() as con:
                    con.exec_driver_sql(f"ALTER TABLE {tbl.name} ADD COLUMN {col.name} {kind}")


def frame(engine: Engine, query) -> pd.DataFrame:
    with engine.connect() as con:
        result = con.execute(query)
        return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def table(engine: Engine, source: Table) -> pd.DataFrame:
    return frame(engine, select(source).order_by(*source.primary_key.columns))
