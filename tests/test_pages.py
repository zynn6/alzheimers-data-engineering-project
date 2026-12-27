"""Opens every page the way Streamlit does."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from tracker import care, reminders, ui
from tracker.db import courses, make_engine, table
from tracker.db import reminders as rem

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("NURSE_PASSWORD", "secret")
    monkeypatch.setattr(ui, "start_reminder_loop", lambda: None)
    st.cache_resource.clear()
    yield make_engine(url)
    st.cache_resource.clear()


def app(signed_in=False):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    at.session_state["signed_in"] = signed_in
    return at


@pytest.mark.parametrize("page", ["today", "patient", "graphs", "report", "reminders", "pipelines"])
def test_pages_open(engine, page):
    at = app(signed_in=True).run()
    at.switch_page(f"views/{page}.py").run()
    assert not at.exception
    assert at.title


def test_nurse_sets_a_course_and_the_patient_answers(engine):
    at = app(signed_in=True).run()
    at.switch_page("views/patient.py").run()
    at.text_input[1].set_value("ahmad@example.com")
    at.checkbox[0].check()
    next(b for b in at.button if b.label == "Save contact").click().run()
    at.number_input[0].set_value(14)
    next(b for b in at.button if b.label == "Start course").click().run()
    assert not at.exception
    assert at.success[0].value == "Reminders are on."
    course = table(engine, courses).iloc[-1]
    assert (course["end_date"] - course["start_date"]).days == 13

    assert reminders.send_now(engine, ui.settings(), int(course["id"])) == "preview"
    token = table(engine, rem).iloc[0]["token"]
    patient = app()
    patient.query_params["checkin"] = token
    patient.run()
    assert "Patient" not in [t.value for t in patient.title]
    patient.button[0].click().run()
    patient.button(key="mood4").click().run()
    assert patient.success and not patient.exception
    person = (
        care.overview(engine, ui.today()).set_index("patient_id").loc[int(course["patient_id"])]
    )
    assert (person["today"], person["mood"]) == ("Taken", 4)


def test_unknown_link_shows_no_patient_data(engine):
    at = app()
    at.query_params["checkin"] = "guess"
    at.run()
    assert at.title[0].value == "This link is no longer open"
    assert not at.button


def test_nurse_pages_need_the_password(engine, monkeypatch):
    monkeypatch.setattr("tracker.auth.GUESS_DELAY", 0)
    at = app().run()
    assert at.title[0].value == "Nurse sign in" and not at.dataframe
    at.text_input[0].set_value("wrong")
    at.button[0].click().run()
    assert at.error and not at.dataframe
    at.text_input[0].set_value("secret")
    at.button[0].click().run()
    assert at.title[0].value == "Today" and not at.exception


def test_app_stays_locked_without_a_password(engine, monkeypatch):
    monkeypatch.setenv("NURSE_PASSWORD", "")
    at = app().run()
    assert at.error and not at.text_input and not at.dataframe
