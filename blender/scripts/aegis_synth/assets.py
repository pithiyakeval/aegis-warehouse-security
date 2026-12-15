"""Optional third-party assets: a licence gate in front of anything not generated procedurally.

The scene builds entirely from procedural geometry and materials. An external asset (a
texture, a model) is used only if it is recorded in ``blender/assets/asset_manifest.json``
with its provider, source URL, licence, download date, attribution and modifications, the
licence is on the allow-list, and the file on disk matches the recorded SHA-256. Anything
else is refused, never silently used.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

MANIFEST_FORMAT = "aegis-synth-assets/1"
ALLOWED_LICENSES = {"CC0-1.0"}
ALLOWED_PROVIDERS = {
    "Poly Haven": ("polyhaven.com",),
    "ambientCG": ("ambientcg.com",),
    "Kenney": ("kenney.nl",),
    "Quaternius": ("quaternius.com",),
}
REQUIRED_FIELDS = (
    "asset_id",
    "name",
    "provider",
    "source_url",
    "license",
    "license_url",
    "download_date",
    "attribution",
    "modifications",
    "local_path",
    "sha256",
    "used_for",
)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class AssetPolicyError(ValueError):
    """An asset record is incomplete, or its licence or source is not allowed."""


@dataclass(frozen=True)
class AssetRecord:
    asset_id: str
    name: str
    provider: str
    source_url: str
    license: str
    license_url: str
    download_date: str
    attribution: str
    modifications: str
    local_path: str
    sha256: str
    used_for: str


def check_record(raw: Mapping[str, Any]) -> AssetRecord:
    missing = [f for f in REQUIRED_FIELDS if not str(raw.get(f, "")).strip()]
    asset = raw.get("asset_id", "<unnamed>")
    if missing:
        raise AssetPolicyError(f"asset {asset}: missing {', '.join(missing)}")
    rec = AssetRecord(**{f: str(raw[f]).strip() for f in REQUIRED_FIELDS})
    if rec.license not in ALLOWED_LICENSES:
        raise AssetPolicyError(
            f"asset {asset}: licence {rec.license!r} is not allowed (allowed: {sorted(ALLOWED_LICENSES)})"
        )
    hosts = ALLOWED_PROVIDERS.get(rec.provider)
    if hosts is None:
        raise AssetPolicyError(f"asset {asset}: provider {rec.provider!r} is not on the allow-list")
    url = urlparse(rec.source_url)
    host = (url.hostname or "").lower()
    if url.scheme != "https" or not any(host == h or host.endswith("." + h) for h in hosts):
        raise AssetPolicyError(f"asset {asset}: source URL must be https on {hosts}")
    if not _DATE.match(rec.download_date):
        raise AssetPolicyError(f"asset {asset}: download_date must be YYYY-MM-DD")
    if not _SHA.match(rec.sha256):
        raise AssetPolicyError(f"asset {asset}: sha256 must be 64 lowercase hex characters")
    if Path(rec.local_path).is_absolute() or ".." in Path(rec.local_path).parts:
        raise AssetPolicyError(f"asset {asset}: local_path must be relative to the repository")
    return rec


def load_manifest(path: str | Path) -> tuple[list[AssetRecord], str]:
    """Return the checked records and the manifest's SHA-256."""
    data = Path(path).read_bytes()
    raw = json.loads(data.decode("utf-8"))
    if raw.get("format") != MANIFEST_FORMAT:
        raise AssetPolicyError(f"{path}: format must be {MANIFEST_FORMAT!r}")
    records = [check_record(r) for r in raw.get("assets", [])]
    ids = [r.asset_id for r in records]
    if len(ids) != len(set(ids)):
        raise AssetPolicyError(f"{path}: duplicate asset ids")
    return records, hashlib.sha256(data).hexdigest()


def resolve_optional(records: list[AssetRecord], asset_id: str, repo_root: str | Path) -> Path | None:
    """Path of a recorded asset if present on disk with the recorded hash; otherwise None.

    A file that is present but does not match its hash raises, rather than being used.
    """
    rec = next((r for r in records if r.asset_id == asset_id), None)
    if rec is None:
        return None
    path = Path(repo_root) / rec.local_path
    if not path.is_file():
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != rec.sha256:
        raise AssetPolicyError(f"asset {asset_id}: {path} does not match its recorded sha256")
    return path
