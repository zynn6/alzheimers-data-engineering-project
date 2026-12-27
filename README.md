# Alzheimer's care tracker

[![Tests](https://github.com/zynn6/alzheimers-data-engineering-project/actions/workflows/tests.yml/badge.svg)](https://github.com/zynn6/alzheimers-data-engineering-project/actions/workflows/tests.yml)

A Streamlit app that cleans the hospital's patient file and lets a nurse follow
Alzheimer's patients day by day. Patients get an email at their medication time,
answer whether they took it and how they feel, and the nurse sees the answers.

![The Today page lists each patient with today's dose, answer and feeling](docs/images/today.png)

| Page | What it is for |
|---|---|
| Today | Every patient's dose, answer and feeling for the day |
| Patient | Contact details, medication courses and past answers |
| Graphs | How many patients cooperate, how they feel, and trends |
| Weekly report | One line per patient, with a download for Excel |
| Reminders | Who gets emails, why someone does not, and what was sent |
| Data pipelines | Each cleaning step, its row counts and the problems it found |

The screenshots show invented answers from `scripts/seed_demo.py`.

<details>
<summary>More screenshots</summary>

What a patient sees after tapping the link in the email:

![Check-in page on a phone, in three steps](docs/images/check-in.png)

Graphs:

![Graphs page](docs/images/graphs.png)

Data pipelines:

![Data pipelines page](docs/images/pipelines.png)

</details>

## How the data flows

```
raw_patients_data.csv                    patient taps an answer in the email link
        |                                               |
  bronze_patients   (raw copy)              bronze_answers   (every tap, as received)
        |                                               |
  "Hospital file" pipeline  -- courses -->  reminders sent  -->  "Daily answers" pipeline
        |                                                               |
  patients, courses                             silver_doses       (one clean row per dose)
                                                gold_patient_days  (totals per patient and day)
                                                        |
                                        Today, Graphs and Weekly report pages
```

Both pipelines run through `tracker/pipelines/runner.py`, which records each step, its
row counts and every data problem. The Data pipelines page shows all of it. A failed
step stops the run before anything is loaded.

## Run it

```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # then fill it in
streamlit run app.py
```

Set `NURSE_PASSWORD` first: the nurse pages stay locked without it. Everything
else is optional for a first look. Without the SMTP settings no email is sent,
and the Reminders page has links that open the check-in page a patient would see.

To see the app full of invented answers:

```bash
python scripts/seed_demo.py
NURSE_PASSWORD=demo DATABASE_URL=sqlite:///data/demo.db streamlit run app.py
```

(A `DATABASE_URL` in `secrets.toml` wins over the one on the command line, so leave
it out of that file while you try the demo.)

## Start a patient's reminders

1. Open the patient, enter their email and tick the consent box.
2. Set the medication, time, first day and number of days.

Only patients diagnosed with Alzheimer's get reminders. The courses in the
hospital file all ended in 2025, so each patient needs a new one.

## Put it online

1. Create a Postgres database. Hosted apps lose local files when they restart, so
   the SQLite default is only for your own computer.
2. Deploy `app.py` on Streamlit Community Cloud and paste your settings into its Secrets.
3. Set `APP_URL` to the public address, because the links in emails use it.
4. Add the same settings, except `NURSE_PASSWORD`, as Actions secrets in this
   GitHub repository. `.github/workflows/reminders.yml` then sends reminders while
   the app is asleep.

## When reminders go out

* The app checks on the first second of every minute while it is awake.
* The GitHub schedule starts once an hour and waits for each dose in the next 100
  minutes, so a dose goes out on time even if GitHub starts up to 40 minutes late.
  If it starts later than that, or skips an hour, a dose can be late.
* A reminder more than 3 hours late is not sent, because it could cause a wrong
  dose. The nurse sees it as an email problem.
* Reminders end after the last day of the course, or at once when the nurse presses Stop.
* A reminder is sent at most once, even with the app and the schedule both running.

## How the code is organised

| File | What it does |
|---|---|
| `app.py` | The list of pages, and who may see them |
| `views/` | One file per page. Layout only |
| `tracker/config.py` | Every setting and limit, such as the 80% cooperation line |
| `tracker/db.py` | The tables and the connection |
| `tracker/pipelines/patients.py` | Cleans the hospital file |
| `tracker/pipelines/doses.py` | Cleans the answers and builds the totals the pages read |
| `tracker/pipelines/runner.py` | Runs the steps of any pipeline and records them |
| `tracker/care.py` | Contacts, courses and today's status |
| `tracker/reminders.py` | Which reminder is due, sending it, saving the answer |
| `tracker/alerts.py` | When the nurse is emailed |
| `tracker/jobs.py` | Runs the timed work |
| `tracker/mailer.py` | The email texts and SMTP |
| `data/raw/` | The hospital file |
| `scripts/` | The demo data, and the script version of the hospital file |
| `tests/` | Tests for the rules and for every page |
| `tracker/metrics.py`, `charts.py`, `report.py` | Numbers, graphs, weekly report |

## Add something

| To add | Do this |
|---|---|
| A page | Create `views/my_page.py` and add one `st.Page` line in `app.py` |
| A cleaning step | Write `def my_step(df, ctx)` that returns the table, and add it to `STEPS` in that pipeline |
| A pipeline | Copy the shape of `pipelines/doses.py` and add it to `PIPELINES` in `views/pipelines.py` |
| A column in the hospital file | In `pipelines/patients.py`, add it to `COLUMNS`, clean it in `standardise`, save it in `load` |
| A column in the database | Add it to its table in `db.py`. Existing databases get it at the next start, and old rows are empty |
| A question for patients | Add a column to `reminders`, save it in `reminders.answer`, show it in `views/checkin.py`. Add it to `bronze_answers` and `pipelines/doses.py` to use it in graphs |
| A graph | Write a function in `charts.py` and show it in `views/graphs.py` |
| A nurse alert | Add a case to `reason` in `alerts.py` |
| A timed job | Call it from `check` in `jobs.py` |
| A setting | Add it to `Settings` and `load_settings` in `config.py` |

Run the tests after a change: `pip install pytest`, then `python -m pytest`.

## Data rules

* Nothing clinical is guessed. A missing age, consent or end date stays missing and
  is listed on the Data pipelines page.
* Running the hospital file pipeline again keeps the emails, consents and courses a nurse entered.
* Missing consent counts as no consent.
* This is not a certified medical system. Check the privacy
  rules that apply to you before using real patients' data.
