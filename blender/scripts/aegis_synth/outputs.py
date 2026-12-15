"""Deterministic serialisation and write-once file output.

Generated artifacts are never silently replaced: :func:`write_once` writes a file only if it
does not exist, accepts an existing file whose bytes are identical (a deterministic re-run),
and refuses anything else.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any


class OutputExistsError(FileExistsError):
    """A different artifact already exists at the target path; it was left untouched."""


def r6(value: float) -> float:
    """Round to 6 decimals (micrometres / microseconds) and normalise -0.0 to 0.0."""
    if not math.isfinite(value):
        raise ValueError(f"non-finite value {value!r} cannot be serialised")
    rounded = round(float(value), 6)
    return 0.0 if rounded == 0 else rounded


def r6v(values: Any) -> list[float]:
    return [r6(v) for v in values]


def canonical_json(obj: Any, *, indent: int | None = 2) -> str:
    """Stable JSON text: sorted keys, fixed separators, trailing newline."""
    separators = (",", ": ") if indent is not None else (",", ":")
    return (
        json.dumps(
            obj, indent=indent, sort_keys=True, ensure_ascii=False, separators=separators, allow_nan=False
        )
        + "\n"
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def tree_sha256(*roots: str | Path) -> str:
    """One hash over every .py / .json file under the given directories (caches excluded).

    Covers relative paths and contents, so any edit to a generator script changes it.
    """
    entries = []
    for root in roots:
        base = Path(root)
        for path in sorted(base.rglob("*")):
            if path.suffix in {".py", ".json"} and path.is_file() and "__pycache__" not in path.parts:
                rel = f"{base.name}/{path.relative_to(base).as_posix()}"
                entries.append(f"{rel}\0{sha256_file(path)}")
    return sha256_bytes("\n".join(entries).encode("utf-8"))


def json_sha256(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj, indent=None).encode("utf-8"))


def atomic_write(path: str | Path, data: bytes) -> None:
    """Write via a temporary sibling and rename, so a crash never leaves a half file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.partial")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def write_once(path: str | Path, data: bytes) -> str:
    """Create ``path`` with ``data``. Returns ``"written"`` or ``"unchanged"``.

    Raises :class:`OutputExistsError` if the file exists with different content.
    """
    target = Path(path)
    if target.exists():
        if target.read_bytes() == data:
            return "unchanged"
        raise OutputExistsError(
            f"{target} already exists with different content; it was not overwritten. "
            "Move it aside (or pick a new output directory) to regenerate."
        )
    atomic_write(target, data)
    return "written"


def write_json_once(path: str | Path, obj: Any) -> str:
    return write_once(path, canonical_json(obj).encode("utf-8"))
