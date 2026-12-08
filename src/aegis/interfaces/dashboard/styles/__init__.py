"""The AEGIS dashboard stylesheet (dark navy, cyan/violet accents)."""
from __future__ import annotations

from functools import lru_cache
from importlib.resources import files

import streamlit as st


@lru_cache(maxsize=1)
def stylesheet() -> str:
    return files(__package__).joinpath("aegis.css").read_text(encoding="utf-8")


def inject_styles() -> None:
    st.markdown(f"<style>\n{stylesheet()}</style>", unsafe_allow_html=True)
