"""Sidebar (below the workspace navigation): the Simulation Lab session controls, grouped and
labelled: last reported (simulated) drone state, replay, manual observation and rule thresholds.
They change only this browser session's in-memory scripted pipeline. Widget keys are unchanged."""
from __future__ import annotations

import time
from datetime import date, datetime
from datetime import time as dt_time

import streamlit as st

from aegis.bootstrap.container import demo_observations
from aegis.core.exceptions import InvalidObservationError
from aegis.domain.observations import Observation
from aegis.domain.security_rules.entities import DEFAULT
from aegis.interfaces.dashboard.components.cards import esc
from aegis.interfaces.dashboard.constants import LOCATIONS, ZONE_NAME
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.state import empty_pipeline, full_day_pipeline, ss, swap_pipeline
from aegis.interfaces.dashboard.styles.tokens import COLOR


def render_sidebar(ctx: DashboardContext) -> None:
    with st.sidebar:
        st.markdown('<div class="nav-group">Simulation Lab · session controls</div>', unsafe_allow_html=True)
        with st.expander("Scripted session", expanded=False):
            _drone_status(ctx)
            _simulation_controls()
            _manual_observation(ctx)
            _rule_thresholds()
            st.caption("Demo dataset · 06–07 Dec 2026 · scripted text observations held in memory "
                       "for this browser session. Stored missions are not affected.")


def _drone_status(ctx: DashboardContext) -> None:
    last = ctx.last
    # A missing reading (no observation yet, or a reading without battery/altitude) shows "—";
    # it is never drawn as 0 % or treated as low battery.
    batt = last.battery_pct if last else None
    alt = last.altitude_m if last else None
    low = batt is not None and batt < ctx.pipeline.rule_config.battery_low_pct
    bcol = COLOR["state-attention"] if low else COLOR["state-ok"]
    width = batt if batt is not None else 0
    batt_label = f"{batt:.0f}%" if batt is not None else "—"
    alt_label = f"{alt:.0f} m" if alt is not None else "—"
    st.markdown(
        f'<div class="side-unit"><div class="eyebrow">DRONE · LAST REPORTED (SIMULATED)</div>'
        f'<div class="big">{esc(last.location) if last else "Idle"}'
        f'<span style="color:var(--muted);font-weight:500;font-size:.8rem"> · '
        f'{esc(ZONE_NAME.get(last.location, "")) if last else "no telemetry"}</span></div>'
        f'<div class="bar"><div style="width:{width}%;background:{bcol}"></div></div>'
        f'<div style="display:flex;justify-content:space-between;font-size:.74rem;color:var(--muted)">'
        f'<span>🔋 {batt_label}</span><span>↕ {alt_label}</span>'
        f'</div></div>',
        unsafe_allow_html=True)
    route = " → ".join(f"**{p}**" if last and last.location == p else p for p in LOCATIONS)
    st.caption(f"Patrol route: {route}. Values come from the last processed observation, "
               "not a live drone link.")


def _simulation_controls() -> None:
    if st.button("▶  Replay the day", type="primary", width="stretch"):
        fresh = empty_pipeline()
        bar = st.progress(0, text="Replaying the warehouse day...")
        live = st.empty()
        story = demo_observations()
        for n, obs in enumerate(story, 1):
            res = fresh.process(obs)
            state = " · ".join(x.kind for x in res.notifications) or "no new alert"
            live.info(f"{obs.timestamp:%d %b %H:%M} · {obs.drone_location} · {state}")
            bar.progress(n / len(story), text=f"Observation {n} of {len(story)}")
            time.sleep(0.3)
        swap_pipeline(fresh)
        st.rerun()
    c1, c2 = st.columns(2)
    if c1.button("Load full day", width="stretch"):
        swap_pipeline(full_day_pipeline())
        st.rerun()
    if c2.button("Reset", width="stretch"):
        swap_pipeline(empty_pipeline())
        st.rerun()


def _manual_observation(ctx: DashboardContext) -> None:
    last = ctx.last
    st.markdown('<div class="nav-group">Send your own observation</div>', unsafe_allow_html=True)
    with st.form("inject"):
        d = st.date_input("Date", value=last.timestamp.date() if last else date(2026, 12, 7))
        t = st.time_input("Time", value=dt_time(3, 30), step=60)
        loc = st.selectbox("Drone location", LOCATIONS)
        batt_in = st.slider("Battery %", 0, 100, 60)
        alt_m = st.number_input("Altitude (m)", 0.0, 120.0, 20.0)
        text = st.text_input("Camera sees", placeholder="A white van at the gate")
        if st.form_submit_button("Send to the brain", width="stretch"):
            obs = Observation(timestamp=datetime.combine(d, t), drone_location=loc, altitude_m=alt_m,
                              battery_pct=batt_in, camera_text=text.strip())
            try:
                res = ctx.pipeline.process(obs)
            except InvalidObservationError as exc:
                st.error(str(exc))
            else:
                read = ", ".join(x.name for x in res.parsed.detections)
                note = res.notifications[0].headline() if res.notifications else "no new alert"
                ss.flash = f"Brain read: {read or 'nothing unusual'} → {note}"
                st.rerun()


def _rule_thresholds() -> None:
    st.markdown('<div class="nav-group">Rule thresholds</div>', unsafe_allow_html=True)
    with st.container():
        st.slider("Loitering limit (min)", 1, 15, int(DEFAULT.loiter_minutes), key="cfg_loiter")
        st.slider("Low battery below (%)", 10, 40, DEFAULT.battery_low_pct, key="cfg_battery")
        st.slider("Night starts (hour)", 18, 23, DEFAULT.night_start_hour, key="cfg_night_start")
        st.slider("Night ends (hour)", 3, 8, DEFAULT.night_end_hour, key="cfg_night_end")
        if st.button("Apply and re-run the day", width="stretch"):
            swap_pipeline(full_day_pipeline())
            st.rerun()
