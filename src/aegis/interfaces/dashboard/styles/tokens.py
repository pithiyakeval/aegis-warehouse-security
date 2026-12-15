"""AEGIS design tokens: the one source of colour, type and spacing for the dashboard.

The stylesheet reads them as CSS custom properties (``css_variables``); charts and
HTML snippets import them directly. Streamlit's own widgets take their theme from
``.streamlit/config.toml`` (and the ``aegis-dashboard`` launcher flags); a test keeps
both in step with these tokens.

Roles are strict:
- ``accent`` (muted amber) is for interaction only: primary buttons, the active
  navigation marker, selected rows, focus and links. Never for severity, state,
  warnings or charts.
- Severity colours are for incident and rule-hit severity only, and always come
  with a glyph and a label (colour is never the only signal).
- Provenance colours mark where information came from: simulated data, model
  interpretation. Recorded data and deterministic results are neutral.
"""
from __future__ import annotations

from typing import Final

# ---------------------------------------------------------------- colour
COLOR: Final[dict[str, str]] = {
    # canvas and surfaces (hierarchy comes from hairlines, not glow)
    "bg": "#0D0E10",
    "surface-1": "#141518",
    "surface-2": "#1A1C1F",
    "surface-3": "#212327",
    "border": "#2A2C30",
    "border-strong": "#3A3D42",
    # text
    "text-primary": "#ECE8E1",
    "text-secondary": "#A8A39A",
    "text-tertiary": "#8E897F",
    "text-disabled": "#57534D",
    # interaction accent (muted amber)
    "accent": "#C9A45C",
    "accent-hover": "#D8B670",
    "on-accent": "#17130B",
    "accent-text": "#D9B97A",
    "accent-subtle": "#2A241A",
    "focus": "#E3C27E",
    # severity (incidents and rule hits only)
    "sev-critical": "#EC625A",
    "sev-high": "#E07A45",
    "sev-medium": "#D6CF64",
    "sev-low": "#8C9AAB",
    # component and record state
    "state-ok": "#5DAE82",
    "state-attention": "#D6CF64",
    "state-error": "#EC625A",
    "state-offline": "#8E897F",
    # provenance
    "prov-simulated": "#A390E8",
    "prov-simulated-bg": "#231F33",
    "prov-recorded": "#A8A39A",
    "prov-model": "#6DB7B0",
    "prov-model-bg": "#16292A",
}

SEVERITY_COLOR: Final[dict[str, str]] = {
    "CRITICAL": COLOR["sev-critical"], "HIGH": COLOR["sev-high"],
    "MEDIUM": COLOR["sev-medium"], "LOW": COLOR["sev-low"],
}
SEVERITY_GLYPH: Final[dict[str, str]] = {"CRITICAL": "◆", "HIGH": "▲", "MEDIUM": "●", "LOW": "○"}
SEVERITY_ORDER: Final[tuple[str, ...]] = ("CRITICAL", "HIGH", "MEDIUM", "LOW")

# Neutral categorical palette for charts: no severity, provenance or accent colour.
CHART_CATEGORICAL: Final[tuple[str, ...]] = ("#8FA3B8", "#B9AF9C", "#7E9C8F", "#9C93B4", "#C7C2B8",
                                             "#6F8294")

# ---------------------------------------------------------------- type and space
FONT_SANS: Final = "'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif"
FONT_MONO: Final = "'JetBrains Mono', 'Cascadia Mono', Consolas, monospace"
TYPE_SCALE_PX: Final[tuple[int, ...]] = (11, 12, 13, 14, 16, 20, 24)
SPACE_PX: Final[tuple[int, ...]] = (4, 8, 12, 16, 24, 32)
RADIUS_PX: Final[dict[str, int]] = {"control": 4, "panel": 6}
DIALOG_SHADOW: Final = "0 8px 24px rgba(0,0,0,.5)"
MOTION: Final = "120ms ease-out"


def css_variables() -> str:
    """The tokens as a ``:root`` block of CSS custom properties."""
    lines = [f"--{name}:{value};" for name, value in COLOR.items()]
    lines += [f"--font-sans:{FONT_SANS};", f"--font-mono:{FONT_MONO};",
              f"--radius-control:{RADIUS_PX['control']}px;", f"--radius-panel:{RADIUS_PX['panel']}px;",
              f"--shadow-dialog:{DIALOG_SHADOW};", f"--motion:{MOTION};"]
    return ":root{" + "".join(lines) + "}"


# ---------------------------------------------------------------- contrast (WCAG 2.x)
def _channel(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two colours (1.0 to 21.0)."""
    a, b = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (a + 0.05) / (b + 0.05)
