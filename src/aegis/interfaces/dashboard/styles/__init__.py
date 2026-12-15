"""The AEGIS dashboard stylesheet: design tokens (``tokens.py``) as CSS custom properties,
followed by the class-based component styles in ``aegis.css``."""
from __future__ import annotations

from functools import lru_cache
from importlib.resources import files

import streamlit as st

from aegis.interfaces.dashboard.styles.tokens import css_variables


@lru_cache(maxsize=1)
def stylesheet() -> str:
    return css_variables() + "\n" + files(__package__).joinpath("aegis.css").read_text(encoding="utf-8")


def inject_styles() -> None:
    st.markdown(f"<style>\n{stylesheet()}</style>", unsafe_allow_html=True)
