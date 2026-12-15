"""Shared UI primitives of the AEGIS design system (UI-1).

Each function returns escaped HTML (or renders it). Data values are always escaped;
untrusted text (frame descriptions, notes, reasons) is never interpreted as markdown.

Provenance has three independent dimensions, each shown as a tag:
- storage: STORED (configured database) or SESSION (this browser session only);
- source: RECORDED or SIMULATED;
- producer: DETERMINISTIC (rules, queries) or MODEL (language-model interpretation).
"""
from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Literal

import streamlit as st

from aegis.domain.evidence import DataSource, Provenance
from aegis.interfaces.dashboard.styles.tokens import SEVERITY_GLYPH

ProvKind = Literal["stored", "session", "recorded", "simulated", "deterministic", "model", "read-only"]

# tag -> (label, css class, tooltip)
_PROV: dict[str, tuple[str, str, str]] = {
    "stored": ("Stored", "", "Read from the configured database"),
    "session": ("Session", "session", "Held in this browser session only; never written to the database"),
    "recorded": ("Recorded", "", "Imported from a real recording"),
    "simulated": ("Simulated", "simulated", "Generated data, not a real recording"),
    "deterministic": ("Deterministic", "", "Produced by fixed rules and queries; no language model"),
    "model": ("Model", "model", "Language-model interpretation, checked against cited evidence"),
    "read-only": ("Read only", "readonly", "This view cannot change stored records"),
}


def esc(x: object) -> str:
    return html.escape(str(x), quote=True)


def prov_tag(kind: str) -> str:
    label, css, title = _PROV.get(kind, (kind, "", ""))
    return f'<span class="prov {css}" title="{esc(title)}">{esc(label)}</span>'


def prov_tags(kinds: Sequence[str]) -> str:
    return "".join(prov_tag(k) for k in kinds)


def provenance_kinds(p: Provenance) -> tuple[str, ...]:
    """Storage, source and producer tags for stored evidence with this provenance."""
    source = "simulated" if p.source is DataSource.SIMULATED else "recorded"
    return ("stored", source, "deterministic")


def severity_badge(level: str) -> str:
    """Glyph + label + colour: colour is never the only signal."""
    glyph = SEVERITY_GLYPH.get(level, "")
    mark = f'<span class="g" aria-hidden="true">{glyph}</span>' if glyph else ""
    return f'<span class="sev sev-{esc(level)}">{mark}{esc(level)}</span>'


def state_badge(state: str) -> str:
    css = state.replace(" ", "-")
    return f'<span class="badge b-{esc(css)}">{esc(state.replace("_", " "))}</span>'


def id_ref(evidence_id: str, kind: str | None = None) -> str:
    title = f' title="{esc(kind)}"' if kind else ""
    return f'<span class="idref"{title}>{esc(evidence_id)}</span>'


def kv_html(rows: Sequence[tuple[str, str]], columns: int = 1) -> str:
    """Key-value grid. Values are trusted markup built by the caller (escape data first)."""
    cls = "kv cols-2" if columns == 2 else "kv"
    body = "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in rows)
    return f'<dl class="{cls}">{body}</dl>'


def kv_grid(rows: Sequence[tuple[str, str]], columns: int = 1) -> None:
    st.markdown(kv_html(rows, columns), unsafe_allow_html=True)


def limits_html(items: Sequence[str]) -> str:
    if not items:
        return ""
    return '<ul class="limits">' + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>"


def verbatim(text: str) -> None:
    """Untrusted stored text, shown exactly as stored (escaped, whitespace kept)."""
    st.markdown(f'<div class="verbatim">{esc(text)}</div>', unsafe_allow_html=True)


def empty_state(why: str, next_step: str) -> None:
    """What is missing and what to do next (both plain text)."""
    st.markdown(f'<div class="empty"><span class="why-empty">{esc(why)}</span>{esc(next_step)}</div>',
                unsafe_allow_html=True)


def error_state(what: str, effect: str, action: str) -> None:
    """What failed, what it means for this page, and what the operator can do (plain text)."""
    st.markdown(f'<div class="error-state" role="alert"><div class="what">{esc(what)}</div>'
                f'<div class="effect">{esc(effect)}</div><div class="action">{esc(action)}</div></div>',
                unsafe_allow_html=True)
