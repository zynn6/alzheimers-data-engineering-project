"""Shared pieces of the Streamlit pages."""
from __future__ import annotations

import threading
import time
from datetime import date, datetime

import streamlit as st
from sqlalchemy import func, select

from . import jobs
from .config import Settings, load_settings, to_local, utc_now
from .db import make_engine, pipeline_runs
from .pipelines import patients

DELIVERY = {"queued": "Waiting", "preview": "Not sent, email is not set up",
            "sending": "Unclear, check with the patient", "sent": "Sent", "failed": "Failed",
            "skipped": "Not sent, too late"}

OUTCOME_ICONS = {"Taken": "✅", "Not taken": "❌", "No answer": "❔", "Waiting for answer": "⏳",
                 "Email problem": "⚠️", "Not sent yet": "🕒", "No course today": "➖"}


@st.cache_resource(show_spinner="Preparing patient data")
def get_engine():
    engine = make_engine(load_settings().database_url)
    with engine.connect() as con:
        runs = con.execute(select(func.count()).select_from(pipeline_runs)
                           .where(pipeline_runs.c.status == "ok",
                                  pipeline_runs.c.pipeline == patients.NAME)).scalar()
    if not runs:
        patients.refresh(engine)
    return engine


@st.cache_resource
def start_reminder_loop() -> threading.Thread:
    """Check on the first second of every minute for as long as the app is running."""
    engine, settings = get_engine(), load_settings()

    def loop():
        while True:
            try:
                jobs.check(engine, settings)
            except Exception:
                jobs.log.exception("Reminder check failed")
            time.sleep(60 - time.time() % 60)

    thread = threading.Thread(target=loop, daemon=True, name="reminders")
    thread.start()
    return thread


def settings() -> Settings:
    return load_settings()


def local_now() -> datetime:
    return to_local(utc_now(), settings().timezone)


def today() -> date:
    return local_now().date()
