"""Command-line entry points.

``aegis-dashboard`` starts the Streamlit command centre. Extra arguments are
passed to ``streamlit run`` (e.g. ``aegis-dashboard --server.port 8600``).

``aegis-api`` starts the REST API with uvicorn on AEGIS_API_HOST:AEGIS_API_PORT
(default 127.0.0.1:8000); ``--host`` / ``--port`` override them.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

DASHBOARD_APP = Path(__file__).resolve().parent / "interfaces" / "dashboard" / "app.py"

# Same values as .streamlit/config.toml, passed explicitly so the dashboard looks
# right whatever directory it is started from. Later arguments override these.
STREAMLIT_FLAGS = [
    "--theme.base=dark",
    "--theme.primaryColor=#3ddcff",
    "--theme.backgroundColor=#070b14",
    "--theme.secondaryBackgroundColor=#0e1626",
    "--theme.textColor=#e8eef8",
    "--browser.gatherUsageStats=false",
]


def run_dashboard(argv: list[str] | None = None) -> None:
    from streamlit.web import cli as streamlit_cli

    args = sys.argv[1:] if argv is None else argv
    sys.argv = ["streamlit", "run", str(DASHBOARD_APP), *STREAMLIT_FLAGS, *args]
    streamlit_cli.main()


def run_api(argv: list[str] | None = None) -> None:
    import argparse

    import uvicorn

    from aegis.core.config import Settings

    settings = Settings.from_env()
    parser = argparse.ArgumentParser(prog="aegis-api", description="Run the AEGIS REST API.")
    parser.add_argument("--host", default=settings.api_host, help="bind address (default: AEGIS_API_HOST)")
    parser.add_argument("--port", type=int, default=settings.api_port, help="port (default: AEGIS_API_PORT)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    # The app reads AEGIS_API_HOST when it is imported: pass the actual bind address on, so the
    # localhost-only analysis write (D8) is left out when --host binds a non-loopback address.
    os.environ["AEGIS_API_HOST"] = args.host
    uvicorn.run("aegis.interfaces.api.app:app", host=args.host, port=args.port,
                log_level=settings.log_level.lower())


if __name__ == "__main__":
    run_dashboard()
