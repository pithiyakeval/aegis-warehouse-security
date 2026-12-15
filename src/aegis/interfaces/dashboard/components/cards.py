"""HTML components of the AEGIS design system. Every value is escaped before it reaches the page.

Only the ``empty`` and ``notice`` bodies accept trusted markup (``<b>``) written in
this codebase; data values must go through ``esc``.
"""
from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

import streamlit as st

from aegis.application.system_status import ComponentStatus
from aegis.domain.incidents.entities import Incident, Notification
from aegis.interfaces.dashboard.constants import ACCENT, LEVEL_COLOUR, ZONE_NAME
from aegis.interfaces.dashboard.formatting import inc_id, ts_short
from aegis.interfaces.dashboard.styles.tokens import SEVERITY_GLYPH


def esc(x: object) -> str:
    return html.escape(str(x), quote=True)


def card(key: str, body: str, on_click: Callable[..., None], args: tuple[Any, ...] = (),
         action: str = "OPEN / FILTER  ↗", help_text: str = "Open the matching records") -> None:
    """A data card with a real, keyboard-accessible action button directly beneath it."""
    with st.container(key=f"card_{key}"):
        st.markdown(body, unsafe_allow_html=True)
        st.button(action, key=f"btn_{key}", on_click=on_click, args=args, help=help_text)


def kpi_html(label: str, value: object, note: str, icon: str, selected: bool,
             accent: str = ACCENT) -> str:
    return (f'<div class="kpi{" sel" if selected else ""}" style="--accent-c:{accent}">'
            f'<div class="lbl"><span>{esc(label)}</span><span>{icon}</span></div>'
            f'<div class="val">{esc(value)}</div><div class="note">{esc(note)}</div>'
            f'<div class="cta">{"SHOWING BELOW" if selected else "FILTER BELOW ›"}</div></div>')


def pill(level: str) -> str:
    """Severity pill: glyph + label + colour (colour is never the only signal)."""
    glyph = SEVERITY_GLYPH.get(level, "")
    mark = f'<span aria-hidden="true">{glyph}</span>' if glyph else ""
    return f'<span class="pill p-{esc(level)}">{mark}{esc(level)}</span>'


def badge(state: str) -> str:
    """Status badge (RUNNING, COMPLETED, FAILED, SIMULATED, OFFLINE, review statuses ...)."""
    css = state.replace(" ", "-")
    return f'<span class="badge b-{esc(css)}">{esc(state.replace("_", " "))}</span>'


def section(title: str, hint: str = "") -> None:
    st.markdown(f'<div class="section"><h3>{esc(title)}</h3><span class="hint">{esc(hint)}</span></div>',
                unsafe_allow_html=True)


def panel_head(title: str, sub: str = "") -> None:
    st.markdown(f'<div class="ph"><b>{esc(title)}</b><span>{esc(sub)}</span></div>', unsafe_allow_html=True)


def empty(msg: str, why: str | None = None) -> None:
    """Empty state: what is missing (`why`) and the next step (`msg`). Both are trusted markup."""
    head = f'<span class="why-empty">{why}</span>' if why else ""
    st.markdown(f'<div class="empty">{head}{msg}</div>', unsafe_allow_html=True)


def notice(text: str, kind: str = "sim", label: str = "") -> None:
    """A compact information banner. `text` is trusted markup; `label` is escaped."""
    tag = f"{badge(label)} " if label else ""
    st.markdown(f'<div class="notice {esc(kind)}">{tag}<div>{text}</div></div>', unsafe_allow_html=True)


def hero(eyebrow: str, text: str, chips: list[str]) -> None:
    """Kept for callers outside the dashboard pages: a notice with an eyebrow and chips."""
    chip_html = "".join(f'<span class="chip">{esc(c)}</span>' for c in chips)
    notice(f'<b>{esc(eyebrow)}</b> · {esc(text)} {chip_html}')


def metric(label: str, value: object, detail: str = "") -> None:
    st.markdown(f'<div class="metric"><div class="k">{esc(label)}</div><div class="v">{esc(value)}</div>'
                f'<div class="d">{esc(detail)}</div></div>', unsafe_allow_html=True)


def mini_metric(label: str, value: object, detail: str = "") -> None:
    metric(label, value, detail)


def status_tile(status: ComponentStatus) -> None:
    source = "probed now" if status.probed else "declared · build capability"
    st.markdown(f'<div class="status-tile"><div class="top"><span class="n">{esc(status.name)}</span>'
                f'{badge(status.state.value)}</div><div class="d">{esc(status.detail)}</div>'
                f'<div class="src">{source}</div></div>', unsafe_allow_html=True)


def incident_card(i: Incident, selected: bool = False, cta: bool = True, review: str | None = None) -> str:
    timeline = "".join(f"<div>{esc(t)}</div>" for t in i.timeline)
    review_html = badge(review) if review else ""
    return (f'<div class="inc{" sel" if selected else ""}{"" if cta else " flat"}" '
            f'style="--c:{LEVEL_COLOUR[i.level.name]}">'
            f'<div class="top">{pill(i.level.name)}<span class="pill p-{i.status}">{esc(i.status.upper())}</span>'
            f'{review_html}<span class="id">{inc_id(i.id)}</span>'
            f'<span class="loc">📍 {esc(i.location)} · {esc(ZONE_NAME.get(i.location, ""))}</span>'
            f'<span class="when">opened {ts_short(i.opened_at)}</span></div>'
            f'<div class="ititle">{esc(i.title)}</div><div class="reason">{esc(i.reason)}</div>'
            f'<div class="action"><b>RECOMMENDED ACTION</b>{esc(i.recommendation)}</div>'
            f'<div class="tl">{timeline}</div>'
            f'<div class="meta">{i.observations} observation(s) merged · lasted {i.duration_minutes:.0f} min'
            f' · automatic status: {esc(i.status)}</div></div>')


def queue_row(i: Incident) -> str:
    return (f'<div class="qrow" style="--c:{LEVEL_COLOUR[i.level.name]}">{pill(i.level.name)}'
            f'<div><div class="qt">{esc(i.title)}</div>'
            f'<div class="qm">{inc_id(i.id)} · {esc(i.location)} · {ts_short(i.opened_at)} · '
            f'{i.observations} frame(s) · {esc(i.status)}</div></div></div>')


def notification_item(n: Notification) -> None:
    st.markdown(f'<div class="nitem" style="--c:{LEVEL_COLOUR[n.level.name]}"><div class="nh"><b>{esc(n.kind)}</b>'
                f'{pill(n.level.name)}<span>{ts_short(n.timestamp)}</span><span>{inc_id(n.incident_id)}</span>'
                f'{"<span>OBS-" + str(n.frame_id) + "</span>" if n.frame_id is not None else ""}</div>'
                f'<div class="nm">{esc(n.title)}</div><div class="na">{esc(n.recommendation)}</div></div>',
                unsafe_allow_html=True)
