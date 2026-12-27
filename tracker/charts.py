"""Altair charts, all on one palette."""

from __future__ import annotations

import altair as alt
import pandas as pd

from .metrics import COUNTED, GROUPS, MOOD_NAMES, average_mood
from .pipelines.doses import MOOD_COLUMNS, OUTCOME_COLUMNS

BLUE, ORANGE, GRAY = "#257de0", "#f47230", "#9c9c9c"
INK, MUTED, GRID = "#191919", "#666666", "#e7e7e7"
OUTCOME_COLORS = dict(zip(COUNTED, [BLUE, ORANGE, GRAY]))
CORNERS = 4


def _finish(chart, height: int):
    return (
        chart.properties(height=height, background="transparent")
        .configure_view(stroke=None)
        .configure_axis(
            labelColor=MUTED,
            titleColor=MUTED,
            gridColor=GRID,
            domain=False,
            ticks=False,
            labelFontSize=13,
            titleFontSize=13,
            titleFontWeight="normal",
        )
        .configure_legend(labelColor=MUTED, labelFontSize=13, title=None, orient="top")
    )


def _count_bars(df: pd.DataFrame, name: str, order: list[str], unit: str):
    base = alt.Chart(df).encode(
        y=alt.Y(f"{name}:N", sort=order, title=None, axis=alt.Axis(labelLimit=200)),
        x=alt.X("count:Q", title=None, axis=None),
        tooltip=[alt.Tooltip(f"{name}:N", title="Group"), alt.Tooltip("count:Q", title=unit)],
    )
    return _finish(
        base.mark_bar(size=24, color=BLUE, cornerRadiusEnd=CORNERS)
        + base.mark_text(align="left", dx=6, fontSize=15, color=INK).encode(text="count:Q"),
        44 * len(order),
    )


def cooperation(per_patient: pd.DataFrame):
    counts = per_patient["group"].value_counts().reindex(GROUPS, fill_value=0)
    return _count_bars(
        counts.rename_axis("group").reset_index(name="count"), "group", GROUPS, "Patients"
    )


def moods(df: pd.DataFrame):
    labels = list(MOOD_NAMES.values())
    counts = pd.DataFrame(
        {"mood": labels, "count": [df[MOOD_COLUMNS[n]].sum() for n in MOOD_NAMES]}
    )
    return _count_bars(counts, "mood", labels, "Answers")


def daily_outcomes(df: pd.DataFrame):
    columns = {OUTCOME_COLUMNS[name]: name for name in COUNTED}
    data = (
        df.groupby("day", as_index=False)[list(columns)]
        .sum()
        .rename(columns=columns)
        .melt("day", var_name="outcome", value_name="count")
        .query("count > 0")
    )
    data["day"] = pd.to_datetime(data["day"]).dt.strftime("%Y-%m-%d")
    data["rank"] = data["outcome"].map(COUNTED.index)
    days = data["day"].nunique()
    return _finish(
        alt.Chart(data)
        .mark_bar(size=max(4, min(24, 560 // max(days, 1))), stroke="#ffffff", strokeWidth=1)
        .encode(
            x=alt.X(
                "day:T",
                title=None,
                scale=alt.Scale(padding=16),
                axis=alt.Axis(
                    format="%d %b", grid=False, tickCount=min(days, 8), labelOverlap=True
                ),
            ),
            y=alt.Y("count:Q", title="Reminders", axis=alt.Axis(tickMinStep=1)),
            color=alt.Color(
                "outcome:N", scale=alt.Scale(domain=COUNTED, range=list(OUTCOME_COLORS.values()))
            ),
            order="rank:Q",
            tooltip=[
                alt.Tooltip("day:T", title="Day", format="%d %b %Y"),
                alt.Tooltip("outcome:N", title="Outcome"),
                alt.Tooltip("count:Q", title="Reminders"),
            ],
        ),
        280,
    )


def mood_trend(df: pd.DataFrame):
    data = df.groupby("day", as_index=False)[list(MOOD_COLUMNS.values())].sum()
    data["mean"], data["count"] = average_mood(data), data[list(MOOD_COLUMNS.values())].sum(axis=1)
    data = data[data["count"] > 0]
    data["day"] = pd.to_datetime(data["day"]).dt.strftime("%Y-%m-%d")
    words = "{" + ",".join(f"'{k}':'{v}'" for k, v in MOOD_NAMES.items()) + "}[datum.value]"
    base = alt.Chart(data).encode(
        x=alt.X(
            "day:T",
            title=None,
            scale=alt.Scale(padding=16),
            axis=alt.Axis(
                format="%d %b", grid=False, tickCount=min(len(data), 8), labelOverlap=True
            ),
        ),
        y=alt.Y(
            "mean:Q",
            title=None,
            scale=alt.Scale(domain=[1, 5]),
            axis=alt.Axis(values=[1, 2, 3, 4, 5], labelExpr=words),
        ),
        tooltip=[
            alt.Tooltip("day:T", title="Day", format="%d %b %Y"),
            alt.Tooltip("mean:Q", title="Average mood (1 to 5)", format=".1f"),
            alt.Tooltip("count:Q", title="Answers"),
        ],
    )
    return _finish(
        base.mark_line(color=BLUE, strokeWidth=2)
        + base.mark_circle(color=BLUE, size=70, opacity=1),
        260,
    )


def patient_shares(per_patient: pd.DataFrame):
    order = per_patient["name"].tolist()
    base = alt.Chart(per_patient[["name", "share", "taken", "counted"]]).encode(
        y=alt.Y("name:N", sort=order, title=None, axis=alt.Axis(labelLimit=200)),
        x=alt.X("share:Q", title=None, scale=alt.Scale(domain=[0, 1.08]), axis=None),
        tooltip=[
            alt.Tooltip("name:N", title="Patient"),
            alt.Tooltip("share:Q", title="Taken", format=".0%"),
            alt.Tooltip("taken:Q", title="Doses taken"),
            alt.Tooltip("counted:Q", title="Reminders"),
        ],
    )
    return _finish(
        base.mark_bar(size=18, color=BLUE, cornerRadiusEnd=CORNERS)
        + base.mark_text(align="left", dx=6, fontSize=13, color=INK).encode(
            text=alt.Text("share:Q", format=".0%")
        ),
        34 * max(len(order), 1),
    )
