"""PNG integrity, write-once outputs, the asset licence gate, ffprobe checks and the encoder."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from aegis_synth import video as videotools
from aegis_synth.assets import AssetPolicyError, check_record, load_manifest, resolve_optional
from aegis_synth.outputs import OutputExistsError, sha256_bytes, write_json_once, write_once
from aegis_synth.pipeline import default_layout, estimate_frames_bytes
from aegis_synth.png_check import frame_filename, inspect_png_bytes, is_complete_frame
from aegis_synth.validation import check_probe, validate_frames

REPO_ROOT = Path(__file__).resolve().parents[3]

# ------------------------------------------------------------------------------------ PNG


def test_valid_png_is_accepted(png_factory):
    info = inspect_png_bytes(png_factory(8, 4))
    assert info.ok and (info.width, info.height) == (8, 4)


@pytest.mark.parametrize(
    "damage",
    [
        lambda b: b[:-20],  # truncated mid-file (interrupted write)
        lambda b: b[:-12],  # IEND missing
        lambda b: b[:40] + bytes([b[40] ^ 0xFF]) + b[41:],  # corrupted image data -> CRC mismatch
        lambda b: b"GIF89a" + b[6:],  # not a PNG
        lambda b: b + b"junk",  # trailing data
    ],
)
def test_damaged_png_is_rejected(png_factory, damage):
    assert not inspect_png_bytes(damage(png_factory(8, 4))).ok


def test_complete_frame_requires_the_expected_size(tmp_path, png_factory):
    path = tmp_path / frame_filename(1)
    path.write_bytes(png_factory(8, 4))
    assert is_complete_frame(path, 8, 4)
    assert not is_complete_frame(path, 16, 4)
    assert frame_filename(42) == "frame_000042.png"


def test_validate_frames_reports_missing_invalid_and_extra(tmp_path, png_factory):
    for f in (1, 2, 4):
        (tmp_path / frame_filename(f)).write_bytes(png_factory(8, 4))
    (tmp_path / frame_filename(3)).write_bytes(png_factory(8, 4)[:-30])
    (tmp_path / frame_filename(9)).write_bytes(png_factory(8, 4))
    report = validate_frames(tmp_path, first=1, last=5, width=8, height=4)
    failed = {c["check"] for c in report.checks if not c["ok"]}
    assert failed == {"frames_present", "no_unexpected_frames", "frames_valid_png"}
    ok = validate_frames(tmp_path, first=1, last=2, width=8, height=4)
    assert {c["check"] for c in ok.checks if not c["ok"]} == {"no_unexpected_frames"}


# ---------------------------------------------------------------------------- write-once


def test_write_once_creates_accepts_identical_and_refuses_different(tmp_path):
    target = tmp_path / "out" / "ground_truth.json"
    assert write_json_once(target, {"a": 1}) == "written"
    assert write_json_once(target, {"a": 1}) == "unchanged"
    before = target.read_bytes()
    with pytest.raises(OutputExistsError):
        write_json_once(target, {"a": 2})
    assert target.read_bytes() == before
    assert not list(target.parent.glob(".*partial"))
    with pytest.raises(OutputExistsError):
        write_once(target, b"other")


# -------------------------------------------------------------------------------- assets


def _record(**overrides):
    base = {
        "asset_id": "ASPHALT-02",
        "name": "Asphalt 02",
        "provider": "Poly Haven",
        "source_url": "https://polyhaven.com/a/asphalt_02",
        "license": "CC0-1.0",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "download_date": "2026-12-14",
        "attribution": "Poly Haven",
        "modifications": "none",
        "local_path": "blender/assets/x.png",
        "sha256": "a" * 64,
        "used_for": "asphalt",
    }
    return {**base, **overrides}


def test_repository_asset_manifest_is_valid_and_empty():
    records, digest = load_manifest(REPO_ROOT / "blender" / "assets" / "asset_manifest.json")
    assert records == [] and len(digest) == 64


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"license": "CC-BY-NC-4.0"}, "licence"),
        ({"license": "Editorial"}, "licence"),
        ({"provider": "SomeMarketplace"}, "provider"),
        ({"source_url": "http://polyhaven.com/a/x"}, "https"),
        ({"source_url": "https://evil.example/polyhaven.com"}, "https"),
        ({"attribution": ""}, "missing"),
        ({"download_date": "14/12/2026"}, "YYYY-MM-DD"),
        ({"local_path": "../outside.png"}, "relative"),
    ],
)
def test_asset_policy_refuses_unlicensed_or_unrecorded_assets(overrides, message):
    with pytest.raises(AssetPolicyError, match=message):
        check_record(_record(**overrides))


def test_optional_asset_is_used_only_with_a_matching_hash(tmp_path):
    data = b"texture-bytes"
    (tmp_path / "blender" / "assets").mkdir(parents=True)
    (tmp_path / "blender" / "assets" / "x.png").write_bytes(data)
    good = check_record(_record(sha256=sha256_bytes(data)))
    assert resolve_optional([good], "ASPHALT-02", tmp_path) == tmp_path / "blender" / "assets" / "x.png"
    assert resolve_optional([good], "NOT-LISTED", tmp_path) is None
    assert (
        resolve_optional(
            [check_record(_record(local_path="blender/assets/missing.png"))], "ASPHALT-02", tmp_path
        )
        is None
    )
    with pytest.raises(AssetPolicyError, match="sha256"):
        resolve_optional([check_record(_record())], "ASPHALT-02", tmp_path)


# ------------------------------------------------------------------------- layout, probe


def test_default_layout_and_disk_estimate():
    full = default_layout(REPO_ROOT, "SYN-001", "syn_001_normal_patrol", "full")
    preview = default_layout(REPO_ROOT, "SYN-001", "syn_001_normal_patrol", "preview")
    assert full.rel(full.video) == "datasets/synthetic/SYN-001/source.mp4"
    assert full.rel(full.frames_dir) == "datasets/synthetic/SYN-001/frames"
    assert preview.rel(preview.ground_truth) == "datasets/synthetic/SYN-001/preview/ground_truth.json"
    assert full.rel(full.blend_path) == "blender/scenes/syn_001_normal_patrol_full.blend"
    assert full.rel(full.plan) == "build/synthetic/SYN-001/full/scene_plan.json"
    assert 2e9 < estimate_frames_bytes(1920, 1080, 900) < 4e9


def _probe(**stream):
    base = {
        "codec_type": "video",
        "codec_name": "h264",
        "pix_fmt": "yuv420p",
        "width": 1920,
        "height": 1080,
        "avg_frame_rate": "30/1",
        "nb_read_frames": "900",
    }
    return {"streams": [{**base, **stream}], "format": {"duration": "30.000000"}}


def test_probe_check_accepts_the_target_video():
    assert check_probe(_probe(), width=1920, height=1080, fps=30, frame_count=900).ok


@pytest.mark.parametrize(
    ("stream", "failed"),
    [
        ({"codec_name": "hevc"}, "codec_h264"),
        ({"nb_read_frames": "899"}, "decoded_frame_count"),
        ({"avg_frame_rate": "25/1"}, "frame_rate"),
        ({"width": 1280}, "resolution"),
        ({"pix_fmt": "yuv444p"}, "pixel_format_yuv420p"),
    ],
)
def test_probe_check_rejects_wrong_videos(stream, failed):
    report = check_probe(_probe(**stream), width=1920, height=1080, fps=30, frame_count=900)
    assert failed in {c["check"] for c in report.checks if not c["ok"]}


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe not installed"
)
def test_real_encode_of_a_small_sequence_validates_and_refuses_overwrite(tmp_path, png_factory):
    frames = tmp_path / "frames"
    frames.mkdir()
    for f in range(1, 31):
        (frames / frame_filename(f)).write_bytes(png_factory(64, 36, (f * 8 % 256, 90, 160)))
    out = tmp_path / "source.mp4"
    ffmpeg, ffprobe = videotools.find_tool("ffmpeg"), videotools.find_tool("ffprobe")
    videotools.encode(ffmpeg, frames, out, fps=15, first_frame=1, frame_count=30, crf=23, preset="ultrafast")
    probe = videotools.probe(ffprobe, out)
    report = check_probe(probe, width=64, height=36, fps=15, frame_count=30)
    assert report.ok, report.failures
    assert videotools.full_decode_errors(ffmpeg, out) == ""
    before = out.read_bytes()
    with pytest.raises(FileExistsError):
        videotools.encode(
            ffmpeg, frames, out, fps=15, first_frame=1, frame_count=30, crf=23, preset="ultrafast"
        )
    assert out.read_bytes() == before
    assert json.loads(json.dumps(probe))["format"]["duration"]
