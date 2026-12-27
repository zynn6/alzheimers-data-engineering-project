import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import insert, select, update

from tracker import alerts, care, jobs, mailer, metrics, reminders, report
from tracker.config import Settings
from tracker.db import (
    bronze_answers,
    bronze_patients,
    courses,
    gold_patient_days,
    make_engine,
    patients,
    pipeline_runs,
    pipeline_steps,
    quality_issues,
    silver_doses,
    table,
)
from tracker.db import reminders as rem
from tracker.pipelines import doses
from tracker.pipelines import patients as hospital_file

DAY = date(2026, 3, 10)
HEADER = ",".join(hospital_file.COLUMNS)


def at(hour, minute=0, day=10):
    return datetime(2026, 3, day, hour, minute)


def config(**changes):
    values = dict(
        app_url="https://app.test",
        timezone="UTC",
        database_url="",
        smtp_host="smtp.test",
        smtp_port=587,
        smtp_user="",
        smtp_password="",
        smtp_from="app@app.test",
        nurse_email="nurse@app.test",
        nurse_password="secret",
    )
    return Settings(**{**values, **changes})


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    hospital_file.refresh(engine)
    return engine


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda settings, msg: sent.append(msg))
    monkeypatch.setattr(reminders, "utc_now", lambda: at(8))
    return sent


@pytest.fixture
def course(engine):
    """Ahmad Ali takes Donepezil at 08:00 for 3 days."""
    care.save_contact(engine, 101, "Ahmad Ali", "ahmad@example.com", True)
    course_id = care.add_course(engine, 101, "Donepezil", time(8), DAY, 3, DAY)
    with engine.begin() as con:
        con.execute(update(courses).where(courses.c.id == course_id).values(created_at=at(7)))
    return course_id


def rows(engine):
    with engine.connect() as con:
        return con.execute(select(rem).order_by(rem.c.due_date)).all()


def write(tmp_path, *lines):
    path = tmp_path / "in.csv"
    path.write_text("\n".join([HEADER, *lines]))
    return path


# --- Pipeline ---


def test_source_file_becomes_one_row_per_patient(engine):
    df = table(engine, patients).set_index("patient_id")
    assert len(df) == 34
    assert (df["diagnosis"] == "Alzheimer").sum() == 10
    assert df.at[105, "diagnosis"] == "No diagnosis"  # "None" in the file
    assert df.at[103, "diagnosis"] == "Unknown"  # blank in the file
    assert df.at[108, "age"] == 58 and df.at[110, "age"] == 52
    assert df.at[123, "name"] == "Patient 123"
    assert df["email"].isna().all()


def test_courses_are_cleaned_but_end_dates_are_never_invented(engine):
    df = table(engine, courses).set_index("patient_id")
    assert df.at[104, "start_date"] == date(2025, 1, 3)  # 2025/01/03
    assert df.at[119, "dose_time"] == "07:30"  # from the course start
    assert df.at[104, "end_date"] is None


def test_running_again_keeps_what_the_nurse_entered(engine, course):
    care.save_contact(engine, 123, "Mariam Said", "m@example.com", False)
    before = len(table(engine, courses))
    hospital_file.refresh(engine)
    df = table(engine, patients).set_index("patient_id")
    assert df.at[101, "email"] == "ahmad@example.com"
    assert df.at[123, "name"] == "Mariam Said" and not df.at[123, "consent"]
    assert len(table(engine, courses)) == before


def test_failed_run_is_recorded_and_changes_nothing(engine, tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("patient_id,age\n101,5\n")
    before = table(engine, patients)
    run_id = hospital_file.refresh(engine, bad)
    assert table(engine, patients).equals(before)
    assert table(engine, pipeline_runs).set_index("id").at[run_id, "status"] == "failed"
    steps = table(engine, pipeline_steps)
    assert list(steps[steps["run_id"] == run_id]["status"]) == ["ok", "failed"] + ["not run"] * 5


def test_messy_values(tmp_path):
    path = write(
        tmp_path,
        "x1,Bad Id,50,None,A,08:00,2025-01-01,2025-02-01,Low,True,",
        "1, Ana  Bo ,150,ALZHEIMER,A,25:99,2025-03-01,2025-02-01,high,True,not-an-email",
        "2,Cy Do,60,alzheimer,A,08:00,2025-01-01,2025-02-01,Low,True,CY@Example.com",
        "2,Cy Do,60,alzheimer,A,08:00,2025-01-01,2025-02-01,Low,False,",
    )
    df, ctx = hospital_file.clean(path)
    one, two = df.set_index("patient_id").loc[1], df.set_index("patient_id").loc[2]
    assert one["name"] == "Ana Bo" and one["diagnosis"] == "Alzheimer" and one["risk"] == "High"
    assert one[["age", "dose_time", "end", "email"]].isna().all()
    assert not two["consent"]  # a refusal in any duplicate wins
    assert two["email"] == "cy@example.com"
    assert any("invalid patient ID" in i["issue"] for i in ctx.issues)


def test_raw_rows_are_kept_untouched(engine):
    raw = table(engine, bronze_patients)
    assert len(raw) == 38
    assert '"diagnosis": "None"' in raw["content"][4]


# --- Daily answers pipeline ---


def test_answers_flow_from_bronze_to_gold(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    token = rows(engine)[0].token
    for change in ({"response": "not_taken"}, {"response": "taken"}, {"mood": 2}, {"mood": 4}):
        reminders.answer(engine, token, DAY, **change)
    doses.refresh(engine, DAY, "UTC")
    assert len(table(engine, bronze_answers)) == 4  # every tap is kept
    dose = table(engine, silver_doses).iloc[0]
    assert (dose["outcome"], dose["mood"]) == ("Taken", 4)
    day = table(engine, gold_patient_days).iloc[0]
    assert (day["taken"], day["not_taken"], day["mood_4"], day["mood_2"]) == (1, 0, 1, 0)


def test_bad_answers_stop_at_validation(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    key = rows(engine)[0].id
    with engine.begin() as con:
        con.execute(
            insert(bronze_answers),
            [
                {"reminder_id": 999, "response": "taken", "received_at": at(9)},
                {"reminder_id": key, "response": "maybe", "received_at": at(9)},
                {"reminder_id": key, "response": "taken", "received_at": at(9, 0, 20)},
            ],
        )
    run_id = doses.refresh(engine, DAY, "UTC")
    assert table(engine, silver_doses)["outcome"].tolist() == ["Waiting for answer"]
    assert (table(engine, quality_issues)["run_id"] == run_id).sum() == 3


def test_pipeline_runs_only_when_something_changed(engine, course, outbox):
    assert doses.refresh(engine, DAY, "UTC")
    assert doses.refresh(engine, DAY, "UTC") is None
    reminders.send_due(engine, config(), at(8))
    assert doses.refresh(engine, DAY, "UTC")
    assert doses.refresh(engine, DAY, "UTC") is None
    assert doses.refresh(engine, date(2026, 3, 11), "UTC")  # yesterday's silence now counts
    assert table(engine, silver_doses)["outcome"].tolist() == ["No answer"]


# --- Reminders ---


def test_reminder_goes_out_once_a_day_for_the_length_of_the_course(engine, course, outbox):
    assert reminders.send_due(engine, config(), at(7, 59)) == {}
    for day in range(10, 16):
        for minute in (0, 1, 30):
            reminders.send_due(engine, config(), at(8, minute, day))
    assert [r.due_date.day for r in rows(engine)] == [10, 11, 12]
    assert len(outbox) == 3
    assert outbox[0]["To"] == "ahmad@example.com"
    body = outbox[0].get_body(("plain",)).get_content()
    assert "Donepezil" in body and f"https://app.test/?checkin={rows(engine)[0].token}" in body
    assert "Donepezil" not in outbox[0]["Subject"]


def test_time_zone_is_respected(engine, course, outbox):
    amman = config(timezone="Asia/Amman")  # UTC+3, so 08:00 is 05:00 UTC
    with engine.begin() as con:
        con.execute(update(courses).values(created_at=at(1)))
    assert reminders.send_due(engine, amman, at(4, 59)) == {}
    assert reminders.send_due(engine, amman, at(5)) == {"sent": 1}


@pytest.mark.parametrize(
    "change", [{"consent": False}, {"consent": None}, {"email": None}, {"diagnosis": "Diabetes"}]
)
def test_nobody_is_emailed_without_consent_address_and_diagnosis(engine, course, outbox, change):
    with engine.begin() as con:
        con.execute(update(patients).where(patients.c.patient_id == 101).values(**change))
    reminders.send_due(engine, config(), at(8))
    assert reminders.send_now(engine, config(), course, at(8)) == "not allowed"
    assert outbox == []


def test_stopped_course_sends_nothing(engine, course, outbox):
    care.stop_course(engine, course)
    assert reminders.send_due(engine, config(), at(8)) == {}
    assert outbox == []


def test_stopping_a_running_course_ends_its_reminders(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    care.stop_course(engine, course)
    reminders.send_due(engine, config(), at(8, 0, 11))
    assert reminders.next_due(engine, config(), at(9)) is None
    assert reminders.send_now(engine, config(), course, at(8, 0, 11)) == "not allowed"
    assert len(outbox) == 1 and len(rows(engine)) == 1


def test_course_stopped_while_reminders_are_going_out(engine, course, outbox, monkeypatch):
    ready = reminders._reachable(engine)  # read just before the nurse presses Stop
    care.stop_course(engine, course)
    monkeypatch.setattr(reminders, "_reachable", lambda engine: ready)
    reminders.send_due(engine, config(), at(8))
    assert outbox == []


def test_late_reminders_are_recorded_but_not_sent(engine, course, outbox):
    reminders.send_due(engine, config(), at(12, 0, 11))
    assert [(r.due_date.day, r.delivery) for r in rows(engine)] == [
        (10, "skipped"),
        (11, "skipped"),
    ]
    assert outbox == []


def test_course_created_after_the_dose_time_starts_tomorrow(engine, course, outbox):
    with engine.begin() as con:
        con.execute(update(courses).values(created_at=at(8, 30)))
    assert reminders.send_due(engine, config(), at(9)) == {}
    assert reminders.send_due(engine, config(), at(8, 0, 11)) == {"sent": 1}


def test_course_saved_during_the_dose_minute_still_goes_out_today(engine, course, outbox):
    with engine.begin() as con:
        con.execute(update(courses).values(created_at=datetime(2026, 3, 10, 8, 0, 20)))
    assert reminders.send_due(engine, config(), at(8, 1)) == {"sent": 1}


def test_two_processes_send_one_email(engine, course, outbox):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: reminders.send_due(engine, config(), at(8)), range(16)))
    assert len(outbox) == 1


def test_failed_sends_are_retried_three_times(engine, course, monkeypatch):
    def refuse(settings, msg):
        raise smtplib.SMTPRecipientsRefused({"ahmad@example.com": (550, b"no")})

    monkeypatch.setattr(mailer, "send", refuse)
    for minute in range(6):
        reminders.send_due(engine, config(), at(8, minute))
    row = rows(engine)[0]
    assert (row.delivery, row.attempts) == ("failed", 3)
    assert "ahmad" not in row.error


def test_without_smtp_nothing_is_marked_as_sent(engine, course, outbox):
    assert reminders.send_due(engine, config(smtp_host=""), at(8)) == {"preview": 1}
    assert rows(engine)[0].delivery == "preview"
    assert reminders.send_due(engine, config(), at(8, 5)) == {"sent": 1}


def test_send_now_is_not_repeated_at_the_dose_time(engine, course, outbox):
    assert reminders.send_now(engine, config(), course, at(7)) == "sent"
    assert reminders.send_now(engine, config(), course, at(7)) == "unchanged"
    reminders.send_due(engine, config(), at(8))
    assert len(outbox) == 1


# --- Answers ---


def test_answers_reach_the_nurse_and_can_be_corrected(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    token = rows(engine)[0].token

    def status():
        doses.refresh(engine, DAY, "UTC")
        return care.overview(engine, DAY).set_index("patient_id").loc[101]

    assert status()["today"] == "Waiting for answer"
    assert reminders.answer(engine, token, DAY, response="not_taken")
    assert status()["today"] == "Not taken"
    reminders.answer(engine, token, DAY, response="taken")
    reminders.answer(engine, token, DAY, mood=4)
    assert (status()["today"], status()["mood"]) == ("Taken", 4)


def test_links_close_after_the_next_day(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    token = rows(engine)[0].token
    assert reminders.find(engine, token, date(2026, 3, 11))
    assert not reminders.answer(engine, token, date(2026, 3, 12), response="taken")
    assert reminders.find(engine, "guess", DAY) is None
    with pytest.raises(ValueError):
        reminders.answer(engine, token, DAY, response="maybe")


# --- Courses ---


def test_course_rules(engine, course):
    with pytest.raises(ValueError, match="already set"):
        care.add_course(engine, 101, "donepezil", time(8), DAY, 10, DAY)
    care.add_course(engine, 101, "Donepezil", time(20), DAY, 10, DAY)  # twice a day is fine
    with pytest.raises(ValueError, match="already be over"):
        care.add_course(engine, 101, "Iron", time(8), date(2026, 3, 1), 2, DAY)
    with pytest.raises(ValueError, match="email"):
        care.save_contact(engine, 101, "Ahmad", "a@b\nBcc: x@y.com", True)


# --- Graphs ---


def test_cooperation_groups(engine):
    def add(pid, *states):
        with engine.begin() as con:
            cid = con.execute(
                insert(courses).values(
                    patient_id=pid, source="nurse", stopped=False, created_at=at(1)
                )
            ).inserted_primary_key[0]
            for n, (delivery, response) in enumerate(states):
                key = con.execute(
                    insert(rem).values(
                        course_id=cid,
                        patient_id=pid,
                        medication="A",
                        due_date=date(2026, 3, 10 - n),
                        dose_time="08:00",
                        token=f"{pid}-{n}",
                        delivery=delivery,
                        attempts=1,
                        response=response,
                    )
                ).inserted_primary_key[0]
                if response:
                    con.execute(
                        insert(bronze_answers).values(
                            reminder_id=key, response=response, received_at=at(9, 0, 10 - n)
                        )
                    )

    yes, no, silent = ("sent", "taken"), ("sent", "not_taken"), ("sent", None)
    add(101, silent, yes, yes, yes, yes, no)  # today's silence is not held against them: 4 of 5
    add(102, yes, no, silent)
    add(104, silent, no, silent)
    add(115, silent, ("skipped", None), ("preview", None))  # nothing reached them
    doses.refresh(engine, DAY, "UTC")
    df = metrics.patient_days(engine, date(2026, 3, 1), DAY)
    people = metrics.by_patient(df).set_index("patient_id")
    assert people["group"].to_dict() == {
        101: "Cooperating",
        102: "Partly cooperating",
        104: "Not cooperating",
    }
    assert people.at[101, "share"] == pytest.approx(0.8)


# --- Scheduler ---


def test_next_due_is_the_exact_time_the_nurse_set(engine, course):
    assert reminders.next_due(engine, config(), at(7)) == at(8)
    assert reminders.next_due(engine, config(), at(8)) == at(8, 0, 11)
    assert reminders.next_due(engine, config(), at(8, 0, 12)) is None  # course is over
    assert reminders.next_due(engine, config(timezone="Asia/Amman"), at(4)) == at(5)


def test_scheduler_waits_for_the_dose_time_then_stops(engine, course, outbox, monkeypatch):
    clock = [datetime(2026, 3, 10, 7, 20, 13)]
    sent_at = []
    monkeypatch.setattr(jobs, "utc_now", lambda: clock[0])
    monkeypatch.setattr(
        jobs.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + timedelta(seconds=s))
    )
    monkeypatch.setattr(mailer, "send", lambda settings, msg: sent_at.append(clock[0]))
    jobs.run_for(engine, config(), 100)
    assert sent_at == [at(8)]
    assert clock[0] == at(8)


def test_scheduler_stays_to_retry_a_failed_email(engine, course, monkeypatch):
    clock, tries = [at(8)], []

    def fail_once(settings, msg):
        tries.append(clock[0])
        if len(tries) == 1:
            raise OSError

    monkeypatch.setattr(jobs, "utc_now", lambda: clock[0])
    monkeypatch.setattr(
        jobs.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + timedelta(seconds=s))
    )
    monkeypatch.setattr(mailer, "send", fail_once)
    jobs.run_for(engine, config(), 0)
    assert tries == [at(8), at(8, 1)]


# --- Nurse alerts ---


def test_nurse_is_told_once_about_a_refused_dose(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    reminders.answer(engine, rows(engine)[0].token, DAY, response="not_taken")
    assert alerts.send_new(engine, config(), at(8, 5)) == 1
    assert alerts.send_new(engine, config(), at(8, 6)) == 0
    assert outbox[-1]["To"] == "nurse@app.test"
    assert "Ahmad Ali" in outbox[-1].get_content() and "Ahmad" not in outbox[-1]["Subject"]


def test_nurse_is_told_about_silence_only_after_the_wait(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    assert alerts.send_new(engine, config(), at(9, 59)) == 0
    assert alerts.send_new(engine, config(), at(10)) == 1


def test_no_alert_for_a_taken_dose_or_without_a_nurse_address(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    assert alerts.send_new(engine, config(nurse_email=""), at(12)) == 0
    reminders.answer(engine, rows(engine)[0].token, DAY, response="taken")
    assert alerts.send_new(engine, config(), at(12)) == 0


def test_failed_alert_is_retried_three_times(engine, course, outbox, monkeypatch):
    reminders.send_due(engine, config(), at(8))
    tries = []

    def refuse(settings, msg):
        tries.append(1)
        raise OSError

    monkeypatch.setattr(mailer, "send", refuse)
    for minute in range(6):
        assert alerts.send_new(engine, config(), at(11, minute)) == 0
    assert len(tries) == 3


# --- Weekly report ---


def test_weekly_report_counts_every_outcome(engine, course, outbox):
    reminders.send_due(engine, config(), at(8))
    reminders.answer(engine, rows(engine)[0].token, DAY, response="taken", mood=5)
    reminders.send_due(engine, config(), at(8, 0, 11))
    reminders.send_due(engine, config(), at(13, 0, 12))  # too late, not sent
    doses.refresh(engine, date(2026, 3, 13), "UTC")
    df = report.weekly(engine, date(2026, 3, 9))
    row = df.iloc[0]
    assert list(row[["Taken", "Not taken", "No answer", "Email not sent"]]) == [1, 0, 1, 1]
    assert report.to_csv(df).startswith(b"\xef\xbb\xbf")  # Excel then reads Arabic names


def test_new_columns_are_added_to_an_existing_database(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    engine = make_engine(url)
    with engine.begin() as con:
        con.exec_driver_sql("ALTER TABLE reminders DROP COLUMN alerted_at")
    assert "alerted_at" in table(make_engine(url), rem).columns
