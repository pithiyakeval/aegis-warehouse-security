"""Logging foundation: one place to configure stdlib logging for AEGIS.

Modules log with ``logging.getLogger(__name__)`` and pass structured context via
``extra={...}``. The formatter appends those fields as ``key=value`` pairs, so
log lines stay greppable without adding a JSON-logging dependency.
"""
from __future__ import annotations

import logging

_STANDARD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class KeyValueFormatter(logging.Formatter):
    """``2026-12-08 10:00:00 INFO aegis.x: message key=value ...``"""

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS}
        if not extras:
            return base
        return base + " " + " ".join(f"{k}={v}" for k, v in sorted(extras.items()))


def configure_logging(level: str = "INFO") -> None:
    """Attach one handler to the ``aegis`` logger. Safe to call more than once."""
    logger = logging.getLogger("aegis")
    logger.setLevel(level)
    if not any(getattr(h, "_aegis", False) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(KeyValueFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler._aegis = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
