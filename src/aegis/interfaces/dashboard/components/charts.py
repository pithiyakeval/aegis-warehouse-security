"""Altair charts in the AEGIS dark theme. Every builder returns None when there is nothing to plot."""
from __future__ import annotations

from typing import Any

import altair as alt
import pandas as pd

from aegis.application.ingestion import SecurityPipeline
from aegis.domain.incidents.entities import Incident
from aegis.interfaces.dashboard.constants import ACCENT, LEVEL_COLOUR, LEVELS, LOCATIONS
from aegis.interfaces.dashboard.services import top_level

_AXIS: dict[str, Any] = {"labelColor": "#9fb2cc", "titleColor": "#9fb2cc", "gridColor": "#ffffff12",
                         "domainColor": "#ffffff22", "labelFontSize": 11}
_LEVEL_SCALE = alt.Scale(domain=list(LEVELS), range=[LEVEL_COLOUR[lv] for lv in LEVELS])


def _theme(chart: Any, height: int) -> Any:
    styled: Any = (chart.properties(height=height, background="transparent")
                   .configure_view(strokeWidth=0).configure_axis(**_AXIS)
                   .configure_legend(labelColor="#c5d3e8", titleColor="#8fa3bf", labelFontSize=11))
    return styled


def patrol_chart(pipeline: SecurityPipeline, selected_location: str | None) -> Any:
    df = pd.DataFrame([{"Time": f.parsed.timestamp, "Location": f.parsed.location,
                        "Level": top_level(f) or "Normal", "Battery": f.parsed.battery_pct,
                        "Observation": f.parsed.raw_text, "ID": f"OBS-{f.frame_id}"} for f in pipeline.frames])
    if df.empty:
        return None
    opacity = (alt.condition(alt.datum.Location == selected_location, alt.value(1), alt.value(.18))
               if selected_location else alt.value(.95))
    domain = list(LEVEL_COLOUR)
    chart = (alt.Chart(df).mark_circle(size=220, stroke="#0a1220", strokeWidth=1.5)
             .encode(x=alt.X("Time:T", title=None, axis=alt.Axis(format="%d %b %H:%M", labelAngle=-20)),
                     y=alt.Y("Location:N", sort=list(LOCATIONS), title=None),
                     color=alt.Color("Level:N", scale=alt.Scale(domain=domain,
                                                                range=[LEVEL_COLOUR[d] for d in domain]),
                                     legend=alt.Legend(title="Alert level", orient="top")),
                     opacity=opacity,
                     tooltip=["ID", alt.Tooltip("Time:T", format="%d %b %H:%M"), "Location", "Level",
                              alt.Tooltip("Battery:Q", format=".0f"), "Observation"]))
    return _theme(chart, 220)


def risk_donut(incidents: list[Incident]) -> Any:
    df = pd.DataFrame([{"Level": lv, "Incidents": sum(1 for i in incidents if i.level.name == lv)}
                       for lv in LEVELS])
    df = df[df["Incidents"] > 0]
    if df.empty:
        return None
    arc = (alt.Chart(df).mark_arc(innerRadius=55, outerRadius=85, stroke="#0a1220", strokeWidth=2)
           .encode(theta=alt.Theta("Incidents:Q", stack=True),
                   color=alt.Color("Level:N", legend=alt.Legend(orient="right", title=None), scale=_LEVEL_SCALE),
                   tooltip=["Level", "Incidents"]))
    total = (alt.Chart(pd.DataFrame({"t": [str(int(df["Incidents"].sum()))]}))
             .mark_text(size=28, fontWeight="bold", color="#e8eef8").encode(text="t:N"))
    return _theme(alt.layer(arc, total), 200)


def bar_chart(df: pd.DataFrame, x: str, y: str, colour: str = ACCENT, sort: list[str] | None = None,
              height: int = 230) -> Any:
    """A simple vertical bar chart of `y` per `x` category."""
    if df.empty or df[y].sum() == 0:
        return None
    chart = (alt.Chart(df).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3, color=colour)
             .encode(x=alt.X(f"{x}:N", sort=sort if sort is not None else None, title=None,
                             axis=alt.Axis(labelAngle=0)),
                     y=alt.Y(f"{y}:Q", title=y), tooltip=[x, y]))
    return _theme(chart, height)


def activity_chart(activity: pd.DataFrame) -> Any:
    if activity.empty:
        return None
    chart = (alt.Chart(activity).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3, color="#61ddff")
             .encode(x=alt.X("Hour:N", sort=None, title=None, axis=alt.Axis(labelAngle=-35)),
                     y=alt.Y("Observations:Q", title="Observations"), tooltip=["Hour", "Observations"]))
    return _theme(chart, 240)


def incidents_over_time_chart(df: pd.DataFrame) -> Any:
    """Stacked incidents per opening hour, coloured by severity."""
    if df.empty:
        return None
    chart = (alt.Chart(df).mark_bar()
             .encode(x=alt.X("Hour:T", title=None, axis=alt.Axis(format="%d %b %H:%M", labelAngle=-30)),
                     y=alt.Y("Incidents:Q", title="Incidents opened", axis=alt.Axis(tickMinStep=1)),
                     color=alt.Color("Level:N", scale=_LEVEL_SCALE, legend=alt.Legend(orient="top", title=None)),
                     tooltip=[alt.Tooltip("Hour:T", format="%d %b %H:00"), "Level", "Incidents"]))
    return _theme(chart, 240)


def zone_incidents_chart(zone_df: pd.DataFrame) -> Any:
    return bar_chart(zone_df, "Location", "Incidents", "#9a8cff", sort=list(LOCATIONS))


def telemetry_chart(df: pd.DataFrame, column: str, colour: str = ACCENT) -> Any:
    """One telemetry value over time. Points mark real records, so gaps stay visible."""
    data = df[["Timestamp", column]].dropna()
    if data.empty:
        return None
    chart = (alt.Chart(data).mark_line(point=True, color=colour, strokeWidth=2)
             .encode(x=alt.X("Timestamp:T", title=None, axis=alt.Axis(format="%H:%M")),
                     y=alt.Y(f"{column}:Q", title=column),
                     tooltip=[alt.Tooltip("Timestamp:T", format="%H:%M:%S"), alt.Tooltip(f"{column}:Q")]))
    return _theme(chart, 190)


# Schematic positions (x, y) of the zones on a 2 x 2 plan. Not to scale, not georeferenced.
SCHEMATIC_POSITION = {"Gate A": (0, 1), "Gate B": (1, 1), "Zone C": (0, 0), "Zone D": (1, 0)}


def schematic_map(df: pd.DataFrame) -> Any:
    """Zone boxes with markers: circle size = observations, colour = highest open severity.

    `df` columns: Location, Zone, Observations, Incidents, Open, Highest, Video frames.
    """
    if df.empty:
        return None
    data = df.copy()
    data["x"] = [SCHEMATIC_POSITION[p][0] for p in data["Location"]]
    data["y"] = [SCHEMATIC_POSITION[p][1] for p in data["Location"]]
    data["x2"], data["y2"] = data["x"] + 0.92, data["y"] + 0.92
    data["cx"], data["cy"] = data["x"] + 0.46, data["y"] + 0.40
    data["ly"] = data["y"] + 0.80
    colours = {**LEVEL_COLOUR, "NONE": "#34d399"}
    scale = alt.Scale(domain=list(colours), range=list(colours.values()))
    base = alt.Chart(data)
    axis_off = alt.Axis(labels=False, ticks=False, grid=False, domain=False, title=None)
    boxes = base.mark_rect(fill="#0e1a2b", stroke="#2a3b55", strokeWidth=1.5, cornerRadius=6).encode(
        x=alt.X("x:Q", axis=axis_off, scale=alt.Scale(domain=[-0.05, 2.0])), x2="x2:Q",
        y=alt.Y("y:Q", axis=axis_off, scale=alt.Scale(domain=[-0.05, 2.0])), y2="y2:Q")
    labels = base.mark_text(color="#e8eef8", fontWeight="bold", fontSize=13).encode(
        x="cx:Q", y="ly:Q", text="Location:N")
    markers = base.mark_circle(opacity=.85, stroke="#0a1220", strokeWidth=1.5).encode(
        x="cx:Q", y="cy:Q",
        size=alt.Size("Observations:Q", scale=alt.Scale(range=[120, 2200]), legend=None),
        color=alt.Color("Highest:N", scale=scale, legend=alt.Legend(title="Highest severity", orient="bottom")),
        tooltip=["Location", "Zone", "Observations", "Incidents", "Open", "Highest", "Video frames"])
    counts = base.mark_text(color="#04111b", fontWeight="bold", fontSize=12).encode(
        x="cx:Q", y="cy:Q", text="Incidents:Q")
    return _theme(alt.layer(boxes, labels, markers, counts), 360)
