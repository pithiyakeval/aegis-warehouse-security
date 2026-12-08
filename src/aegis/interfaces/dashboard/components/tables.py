"""Data tables with severity colouring and sensible column widths."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from aegis.interfaces.dashboard.constants import LEVEL_COLOUR


def style_levels(df: pd.DataFrame) -> Any:
    """A Styler that paints the Level/Alert columns, or the frame itself if it has none."""
    def paint(v: object) -> str:
        c = LEVEL_COLOUR.get(str(v))
        return f"color:#fff;font-weight:700;background-color:{c}55" if c and v != "Normal" else ""
    cols = [c for c in ("Level", "Alert") if c in df.columns]
    if not cols:
        return df
    styler = df.style
    return (styler.map if hasattr(styler, "map") else styler.applymap)(paint, subset=cols)


def show_table(df: pd.DataFrame, height: int | None = None) -> None:
    cfg: dict[str, Any] = {}
    if "Battery" in df.columns:
        cfg["Battery"] = st.column_config.ProgressColumn("Battery", min_value=0, max_value=100, format="%d%%")
    if "Altitude (m)" in df.columns:
        cfg["Altitude (m)"] = st.column_config.NumberColumn("Altitude (m)", format="%d")
    for wide in ("Recommended action", "Reason", "Message", "Camera observation", "Incident", "Rules fired"):
        if wide in df.columns:
            cfg[wide] = st.column_config.TextColumn(wide, width="large")
    kwargs: dict[str, Any] = {"height": height} if height else {}
    st.dataframe(style_levels(df), width="stretch", hide_index=True, column_config=cfg, **kwargs)
