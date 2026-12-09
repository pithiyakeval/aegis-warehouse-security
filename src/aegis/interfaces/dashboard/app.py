"""AEGIS - Warehouse Security Operations. Streamlit entry point.

Run:  aegis-dashboard
 or:  streamlit run src/aegis/interfaces/dashboard/app.py

Navigation is declared explicitly with ``st.navigation`` (see ``constants.NAVIGATION``).
The workspace modules live in ``workspaces/``, deliberately NOT ``pages/``: Streamlit
auto-discovers a ``pages/`` folder next to the entry script and lists every module in
it as a standalone page script, which rendered blank (each module only defines
``render``). See docs/DASHBOARD_FUNCTIONALITY_AUDIT.md.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

import streamlit as st

from aegis.core.exceptions import AegisError
from aegis.core.logging import configure_logging
from aegis.interfaces.dashboard.components.cards import esc
from aegis.interfaces.dashboard.constants import NAVIGATION, WORKSPACES
from aegis.interfaces.dashboard.context import DashboardContext
from aegis.interfaces.dashboard.formatting import ts_short
from aegis.interfaces.dashboard.health import llm_chip
from aegis.interfaces.dashboard.sidebar import render_sidebar
from aegis.interfaces.dashboard.state import init_session_state, settings, ss
from aegis.interfaces.dashboard.styles import inject_styles
from aegis.interfaces.dashboard.workspaces import RENDERERS

log = logging.getLogger(__name__)


def render_header(ctx: DashboardContext, page: str) -> None:
    workspace = WORKSPACES[page]
    last = f"last observation {ts_short(ctx.last.timestamp)}" if ctx.last else "no observations yet"
    llm_text, llm_title = llm_chip()
    left, right = st.columns([5, 1.1], vertical_alignment="bottom")
    left.markdown(
        f'<div class="topbar"><div><div class="eyebrow">AEGIS · WAREHOUSE SECURITY OPERATIONS</div>'
        f'<div class="title">{esc(page)}</div><div class="subtitle">{esc(workspace.summary)}</div></div>'
        f'<div class="status">'
        f'<span class="chip" title="Observations are a scripted demo replay">DATA · SIMULATED</span>'
        f'<span class="chip" title="No drone or camera is connected">DRONE LINK · OFFLINE</span>'
        f'<span class="chip" title="{esc(llm_title)}">{esc(llm_text)}</span>'
        f'<span class="chip mono">{esc(last)}</span></div></div>', unsafe_allow_html=True)
    # A rerun re-reads every store, so this is a real refresh of the stored data.
    right.button("↻ Refresh data", key="refresh", width="stretch",
                 help="Re-read missions, reviews and the current session's pipeline")


def render_workspace(page: str, renderer: Callable[[DashboardContext], None]) -> None:
    """Render one workspace inside an error boundary. Errors are shown AND logged, never hidden."""
    ctx = DashboardContext.build(ss.pipeline)
    render_header(ctx, page)
    try:
        renderer(ctx)
    except AegisError as exc:
        log.warning("workspace refused an operation", extra={"page": page, "error": str(exc)})
        st.error(f"**{page} could not load:** {exc}")
        st.caption("Check the database setting in System settings, then press Refresh data.")
    except Exception as exc:  # boundary: show and log, so one broken panel never blanks the app silently
        log.exception("workspace failed", extra={"page": page})
        st.error(f"**{page} failed with an unexpected {type(exc).__name__}.** The error has been logged. "
                 "Other workspaces are unaffected; press Refresh data to retry.")
        if settings().environment != "production":
            st.exception(exc)


def _page(title: str) -> st.Page:
    workspace = WORKSPACES[title]

    def run() -> None:
        render_workspace(title, RENDERERS[title])

    run.__name__ = f"workspace_{workspace.url_path.replace('-', '_')}"
    return st.Page(run, title=title, icon=workspace.icon, url_path=workspace.url_path,
                   default=title == next(iter(WORKSPACES)))


def _follow_requested_navigation(current: str, pages: dict[str, st.Page]) -> None:
    """Honour ``ss.nav`` written by a callback (or test); otherwise adopt the sidebar's page."""
    requested, rendered = ss.get("nav"), ss.get("_nav_rendered")
    if requested in pages and requested != current and requested != rendered:
        st.switch_page(pages[requested])
    ss.nav = ss._nav_rendered = current


def main() -> None:
    st.set_page_config(page_title="AEGIS | Security Operations", page_icon="◈",
                       layout="wide", initial_sidebar_state="expanded")
    inject_styles()
    configure_logging(settings().log_level)
    init_session_state()

    pages = {title: _page(title) for title in WORKSPACES}
    current = st.navigation({section: [pages[w.title] for w in group] for section, group in NAVIGATION.items()},
                            position="sidebar")
    _follow_requested_navigation(current.title, pages)

    render_sidebar(DashboardContext.build(ss.pipeline))
    if ss.flash:
        st.toast(ss.flash, icon="🛰️")
        ss.flash = None
    current.run()
    st.markdown('<div class="footnote">AEGIS · observations are a scripted simulation · stored missions are '
                'imported or simulated records · no live drone or video stream is connected · the AI analyst '
                'is a language model whose answers are interpretation, checked against cited evidence</div>', unsafe_allow_html=True)


if __name__ == "__main__":
    main()
