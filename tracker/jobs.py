"""Runs the timed work: patient reminders, nurse alerts, then the doses pipeline.

The app calls check() every minute. When the app may be asleep, a scheduler runs
`python -m tracker.jobs --wait 100` instead: it waits for every dose in the next
100 minutes and sends each one at its exact time, so it does not matter if the
scheduler itself starts late.
"""

from __future__ import annotations

import argparse
import logging
import time
from datetime import timedelta

from sqlalchemy import Engine

from . import alerts, reminders
from .config import Settings, load_settings, to_local, utc_now
from .db import make_engine
from .pipelines import doses

log = logging.getLogger(__name__)


def check(engine: Engine, settings: Settings) -> dict[str, int]:
    """Do everything that is due now. Add new timed jobs here."""
    now = utc_now()
    counts = reminders.send_due(engine, settings, now)
    alerted = alerts.send_new(engine, settings, now)
    update_dashboard(engine, settings)
    return counts | ({"in a nurse alert": alerted} if alerted else {})


def update_dashboard(engine: Engine, settings: Settings) -> None:
    """Pass new reminders and answers on to the tables the pages read."""
    doses.refresh(engine, to_local(utc_now(), settings.timezone).date(), settings.timezone)


def run_for(engine: Engine, settings: Settings, minutes: int) -> None:
    """Check now, then at the time of each dose due within these minutes."""
    until = utc_now() + timedelta(minutes=minutes)
    while True:
        counts = check(engine, settings)
        if counts:
            log.info("%s", counts)
        upcoming = reminders.next_due(engine, settings, utc_now())
        wait = 60.0  # look again every minute, to notice changes the nurse makes meanwhile
        if upcoming is not None and upcoming <= until:
            wait = min(wait, max(0, (upcoming - utc_now()).total_seconds()))
        elif not counts.get("failed"):  # a failed email is worth staying for
            return
        time.sleep(wait)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wait",
        type=int,
        default=0,
        metavar="MINUTES",
        help="stay to send doses due within this many minutes",
    )
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    config = load_settings()
    run_for(make_engine(config.database_url), config, parser.parse_args().wait)
