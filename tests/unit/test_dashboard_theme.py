"""The Streamlit theme (.streamlit/config.toml and the aegis-dashboard launcher flags) must
match the design tokens, and the self-hosted fonts it names must exist."""
import tomllib
from pathlib import Path

from aegis.interfaces.dashboard.styles.tokens import CHART_CATEGORICAL, COLOR
from aegis.main import STREAMLIT_FLAGS

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "src" / "aegis" / "interfaces" / "dashboard"
CONFIG = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))

EXPECTED = {
    "primaryColor": COLOR["accent"], "backgroundColor": COLOR["bg"],
    "secondaryBackgroundColor": COLOR["surface-2"], "textColor": COLOR["text-primary"],
    "linkColor": COLOR["accent-text"], "borderColor": COLOR["border"],
}


def test_config_theme_matches_the_tokens():
    theme = CONFIG["theme"]
    assert theme["base"] == "dark"
    for key, value in EXPECTED.items():
        assert theme[key].upper() == value.upper(), key
    assert [c.upper() for c in theme["chartCategoricalColors"]] == [c.upper() for c in CHART_CATEGORICAL]
    assert theme["codeBackgroundColor"].upper() == COLOR["surface-1"].upper()


def test_every_font_face_is_served_from_the_static_folder():
    assert CONFIG["server"]["enableStaticServing"] is True
    faces = CONFIG["theme"]["fontFaces"]
    assert {f["family"] for f in faces} == {"Inter", "JetBrains Mono"}
    for face in faces:
        assert face["url"].startswith("app/static/")
        assert (DASHBOARD / face["url"].removeprefix("app/")).is_file(), face["url"]


def test_the_launcher_flags_carry_the_same_theme():
    flags = dict(f.removeprefix("--").split("=", 1) for f in STREAMLIT_FLAGS)
    for key, value in EXPECTED.items():
        assert flags[f"theme.{key}"].upper() == value.upper(), key
    assert flags["server.enableStaticServing"] == "true"
    assert flags["client.toolbarMode"] == CONFIG["client"]["toolbarMode"] == "minimal"
