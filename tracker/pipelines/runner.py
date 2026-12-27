"""Runs a pipeline's steps in order and records every run, step and data problem.

A step is a function `step(df, ctx)` that returns the table for the next step.
If one fails, the rest do not run, so a bad input never reaches the load step.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import Engine, insert, update

from ..config import utc_now
from ..db import pipeline_runs, pipeline_steps, quality_issues

Step = Callable[[pd.DataFrame | None, "Context"], pd.DataFrame]


@dataclass
class Context:
    """What the steps of one run share."""

    engine: Engine | None = None
    run_id: int = 0
    options: dict = field(default_factory=dict)  # inputs, such as the source file
    issues: list[dict] = field(default_factory=list)
    detail: str = ""  # one sentence about the current step, shown to the nurse

    def issue(self, patient_id, name: str, issue: str, action: str, needs_nurse=False) -> None:
        self.issues.append(
            {
                "patient_id": None if patient_id is None else int(patient_id),
                "field": name,
                "issue": issue,
                "action": action,
                "needs_nurse": needs_nurse,
            }
        )


def run(
    engine: Engine,
    pipeline: str,
    steps: list[tuple[str, Step]],
    fingerprint: str | None = None,
    **options,
) -> int:
    """Run every step, recording each one. Returns the run's ID."""
    ctx = Context(engine=engine, options=options)
    with engine.begin() as con:
        ctx.run_id = con.execute(
            insert(pipeline_runs).values(
                pipeline=pipeline, started_at=utc_now(), status="running", fingerprint=fingerprint
            )
        ).inserted_primary_key[0]
    df, rows_in, error, records = None, None, None, []
    for position, (name, step) in enumerate(steps, 1):
        record = {
            "run_id": ctx.run_id,
            "position": position,
            "name": name,
            "rows_in": None if df is None else len(df),
            "rows_out": None,
            "seconds": 0.0,
        }
        if error:
            record |= {"status": "not run", "detail": "An earlier step failed"}
        else:
            began, ctx.detail = time.perf_counter(), ""
            try:
                df = step(df, ctx)
                record |= {"status": "ok", "rows_out": len(df), "detail": ctx.detail}
            except Exception as exc:
                error = f"{name}: {exc}"
                record |= {"status": "failed", "detail": str(exc)}
            record["seconds"] = round(time.perf_counter() - began, 3)
            if rows_in is None and df is not None:
                rows_in = len(df)
        records.append(record)
    with engine.begin() as con:
        con.execute(insert(pipeline_steps), records)
        if ctx.issues:
            con.execute(insert(quality_issues), [{"run_id": ctx.run_id, **i} for i in ctx.issues])
        con.execute(
            update(pipeline_runs)
            .where(pipeline_runs.c.id == ctx.run_id)
            .values(
                finished_at=utc_now(),
                status="failed" if error else "ok",
                error=error,
                rows_in=rows_in,
                rows_out=None if error or df is None else len(df),
            )
        )
    return ctx.run_id
