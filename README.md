# Alzheimer's care tracker

[![Tests](https://github.com/zynn6/alzheimers-data-engineering-project/actions/workflows/tests.yml/badge.svg)](https://github.com/zynn6/alzheimers-data-engineering-project/actions/workflows/tests.yml)

A Streamlit app that cleans the hospital's patient file and lets a nurse follow
Alzheimer's patients day by day. Patients get an email at their medication time,
answer whether they took it and how they feel, and the nurse sees the answers.

| Page | What it is for |
|---|---|
| Today | Every patient's dose, answer and feeling for the day |
| Patient | Contact details, medication courses and past answers |
| Graphs | How many patients cooperate, how they feel, and trends |
| Weekly report | One line per patient, with a download for Excel |
| Reminders | Who gets emails, why someone does not, and what was sent |
| Data pipelines | Each cleaning step, its row counts and the problems it found |

## Try the demo

`demo/demo.html` lets you try the main pages without installing anything. Download the repo,
then double-click the file to open it in your browser. For example:

1. Press **Sign in**, open a patient, and start or stop a medication course.
2. Press **Patient** at the top, open an email and answer it.
3. Go back to **Nurse** to see the answer on the Today and Graphs pages.

It is a stand-in for the app with invented data: no email is sent, and everything starts over
when you refresh the page. It has its own copy of the app's rules, so a change to the app has
to be made there too.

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

## Run it on your computer

You need [Python](https://www.python.org/downloads/) 3.11 or newer. The tests also run on
Windows and on Python 3.15. These steps are for Windows; the Mac and Linux commands are below.

### Get the code

1. At the top of [the repo page](https://github.com/zynn6/alzheimers-data-engineering-project),
   press the green **Code** button, then **Download ZIP**.
2. In Downloads, right-click the ZIP and choose **Extract All**.
3. Open the extracted folders until you see `app.py`.

### Open a command window there

4. Click the address bar at the top of that folder window, type `cmd` and press Enter.
   The new window should show that folder's path, not just `C:\Users\you>`.

### Install and set the password

5. Install what the app needs. This can take a few minutes:

   ```bat
   python -m pip install -r requirements.txt
   ```

6. Create your settings file and open it:

   ```bat
   copy .streamlit\secrets.toml.example .streamlit\secrets.toml
   notepad .streamlit\secrets.toml
   ```

7. Type a nurse password between the quotes after `NURSE_PASSWORD =`, then save and close
   Notepad. You can leave the mailbox (the `SMTP` lines) for later, but no emails go out
   until it is set.

### Start it

8. Start the app:

   ```bat
   python -m streamlit run app.py
   ```

9. Your browser should open the app. If it doesn't, go to http://localhost:8501. Sign in
   with your nurse password.

Keep the command window open while you use the app, and press Ctrl+C in it to stop.

### See it with invented answers

The graphs stay empty until patients answer. To see them filled with invented answers, press
Ctrl+C to stop the app, then run these in the same window:

```bat
python scripts\seed_demo.py
set DATABASE_URL=sqlite:///data/demo.db
python -m streamlit run app.py
```

The invented answers are kept in a separate database. To go back to your own data, close
that command window and start again from step 4, skipping steps 5 to 7.

### Mac and Linux

Open a terminal in the folder that contains `app.py`:

```bash
python3 -m pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
nano .streamlit/secrets.toml          # set NURSE_PASSWORD
python3 -m streamlit run app.py
```

With invented answers:

```bash
python3 scripts/seed_demo.py
DATABASE_URL=sqlite:///data/demo.db python3 -m streamlit run app.py
```

### If something goes wrong

| If you see | Do this |
|---|---|
| `Could not open requirements file` | The command window is in the wrong folder. Go back to step 3 |
| `'streamlit' is not recognized` | Start the app with `python -m streamlit`, as in step 8 |
| `'python' is not recognized` | Use `py` instead of `python` |
| "The app is locked" | Set `NURSE_PASSWORD` as in step 7, then start the app again |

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
| `demo/` | A working demo in one HTML file |
| `scripts/` | Makes the demo data |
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

After a change, run `pip install pytest ruff`, then `ruff format .`, `ruff check .` and
`python -m pytest`.

## Data rules

* Nothing clinical is guessed. A missing age, consent or end date stays missing and
  is listed on the Data pipelines page.
* Running the hospital file pipeline again keeps the emails, consents and courses a nurse entered.
* Missing consent counts as no consent.
* This is not a certified medical system. Check the privacy
  rules that apply to you before using real patients' data.
