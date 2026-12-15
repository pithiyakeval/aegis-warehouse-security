"""The application shell: wordmark, grouped navigation, global status strip and page header.

Navigation: ``st.navigation(position="hidden")`` owns routing (URL paths, deep links,
``st.switch_page``); this module draws the grouped links with ``st.page_link``. Planned
destinations are listed disabled and labelled "Planned": they are not pages.

Status strip: only facts with a stated basis. The data store is CONFIGURED (never a URL or
path beyond a file name); mission counts are READ from the store (with the read time); the
analyst is PROBED (cached a minute); sensors are DECLARED (none exists in this build). Nothing
pulses or claims to be live.
"""
from __future__ import annotations

import logging
from pathlib import PurePath
from typing import Literal, NamedTuple

import streamlit as st

from aegis.core.exceptions import AegisError
from aegis.interfaces.dashboard.components.primitives import esc, prov_tags
from aegis.interfaces.dashboard.constants import NAVIGATION, PLANNED, WORKSPACES
from aegis.interfaces.dashboard.state import evidence_reader, llm_status, refresh_data, settings, video_store
from aegis.interfaces.dashboard.styles.tokens import COLOR

log = logging.getLogger(__name__)

State = Literal["ok", "attention", "error", "offline", "info"]

_INK, _MUTED = COLOR["text-primary"], COLOR["text-secondary"]
WORDMARK = (                         # an original mark: a hexagonal frame around an open "A"
    '<div class="aegis-mark" role="img" aria-label="AEGIS">'
    '<svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true" focusable="false">'
    f'<path d="M13 1.8 23.2 7.4v11.2L13 24.2 2.8 18.6V7.4Z" fill="none" stroke="{_INK}" stroke-width="1.4"/>'
    f'<path d="M8 17.2 13 7.6l5 9.6" fill="none" stroke="{_INK}" stroke-width="1.4" stroke-linejoin="round"/>'
    f'<path d="M10.1 13.6h5.8" stroke="{_MUTED}" stroke-width="1.4"/></svg>'
    '<div><div class="wm">AEGIS</div><div class="sub">Security operations</div></div></div>'
)


class StatusItem(NamedTuple):
    key: str
    value: str
    state: State
    basis: str               # configured | read | probed | declared
    detail: str


# ---------------------------------------------------------------- navigation
# Streamlit's own page list closes the mobile drawer after a tap; st.page_link does not. This
# listens (once per browser tab) for a tap on a navigation link and, when the drawer overlays the
# page (Streamlit's mobile breakpoint), presses the drawer's own collapse button. No data, no state.
_DRAWER_JS = """
export default function() {
  if (window.__aegisDrawer) return;
  window.__aegisDrawer = true;
  document.addEventListener('click', e => {
    if (!(e.target instanceof Element) || !e.target.closest('.st-key-aegis_nav a')) return;
    if (!window.matchMedia('(max-width: 768px)').matches) return;
    const b = document.querySelector('[data-testid="stSidebarCollapseButton"] button');
    if (b) b.click();
  }, true);
}
"""
_drawer = st.components.v2.component("aegis_nav_drawer", js=_DRAWER_JS)


def render_navigation(pages: dict[str, st.Page], current: str) -> None:
    """Grouped links. The current page's link sits in its own keyed container: Streamlit marks the
    active link only with a generated class, so the stylesheet targets ``st-key-aegis_nav_current``."""
    with st.sidebar, st.container(key="aegis_nav"):
        st.markdown(WORDMARK, unsafe_allow_html=True)
        for group, workspaces in NAVIGATION.items():
            st.markdown(f'<div class="nav-group">{esc(group)}</div>', unsafe_allow_html=True)
            for w in workspaces:
                if w.title == current:
                    with st.container(key="aegis_nav_current"):
                        st.page_link(pages[w.title], label=w.display, icon=w.icon, help=w.summary)
                else:
                    st.page_link(pages[w.title], label=w.display, icon=w.icon, help=w.summary)
            for p in PLANNED.get(group, ()):
                st.markdown(f'<div class="nav-planned" title="{esc(p.summary)}" aria-disabled="true">'
                            f'<span>{esc(p.label)}</span><span class="tag">Planned</span></div>',
                            unsafe_allow_html=True)
        _drawer(key="aegis_drawer")


# ---------------------------------------------------------------- status strip
def store_item() -> StatusItem:
    s = settings()
    if s.uses_turso:
        return StatusItem("Data", "Turso", "info", "configured", "Hosted database configured for this deployment.")
    store = video_store()
    if store.is_persistent:
        name = PurePath(store.database_path).name
        return StatusItem("Data", f"SQLite · {name}", "info", "configured", "Local SQLite file.")
    return StatusItem("Data", "In-memory", "attention", "configured",
                      "Nothing is kept after this browser session ends.")


def missions_item() -> StatusItem:
    try:
        fleet = evidence_reader().fleet()
    except AegisError as exc:
        log.warning("status strip could not read missions", extra={"error": str(exc)})
        return StatusItem("Missions", "unavailable", "error", "read", f"The mission store refused the read: {exc}")
    total = fleet.mission_total
    simulated = sum(1 for m in fleet.missions if m.mission.simulated)
    incidents = sum(len(m.incidents) for m in fleet.missions)
    value = f"{total} stored · {simulated} simulated" if total else "none stored"
    return StatusItem("Missions", value, "info", "read", f"{incidents} stored incident(s).")


def analyst_item() -> StatusItem:
    s = llm_status()
    if not s.configured:
        return StatusItem("Analyst", "not configured", "offline", "probed", s.detail)
    if s.ready:
        return StatusItem("Analyst", f"{s.model} ready", "ok", "probed", "Used only by the AI Analyst.")
    return StatusItem("Analyst", "unavailable", "error", "probed", s.detail)


SENSORS = StatusItem("Sensors", "none connected", "offline", "declared",
                     "No drone link, camera or video stream exists in this build.")


def status_items() -> list[StatusItem]:
    return [store_item(), missions_item(), analyst_item(), SENSORS]


def status_strip() -> None:
    items = status_items()
    read_at = evidence_reader().read_at
    read = f"Read {read_at:%H:%M:%S} UTC" if read_at else "Not read yet"
    body = "".join(f'<span class="si" title="{esc(i.detail)} ({esc(i.basis)})"><span class="dot {i.state}" '
                   f'aria-hidden="true"></span><span class="k">{esc(i.key)}</span><b>{esc(i.value)}</b>'
                   f'<span class="basis">{esc(i.basis)}</span></span>' for i in items)
    left, right = st.columns([8, 1.2], vertical_alignment="center")
    left.markdown(f'<div class="statusbar" role="status" aria-label="Platform status">{body}'
                  f'<span class="read" title="When stored data was last read (system time)">{esc(read)}</span></div>',
                  unsafe_allow_html=True)
    right.button("Refresh", key="refresh", width="stretch", on_click=refresh_data,
                 help="Re-read stored missions, incidents and reviews, and re-check the analyst")


# ---------------------------------------------------------------- page header
def page_header(page: str) -> None:
    w = WORKSPACES[page]
    group = next(g for g, items in NAVIGATION.items() if w in items)
    tags = f'<div class="tags">{prov_tags(w.tags)}</div>' if w.tags else ""
    st.markdown(f'<div class="topbar"><div><div class="eyebrow">{esc(group)}</div>'
                f'<div class="title">{esc(w.display)}</div><div class="subtitle">{esc(w.summary)}</div></div>'
                f"{tags}</div>", unsafe_allow_html=True)
