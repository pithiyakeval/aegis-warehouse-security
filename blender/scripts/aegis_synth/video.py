"""ffmpeg / ffprobe wrappers: encode a validated PNG sequence to H.264 MP4, and probe it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


class ToolMissingError(RuntimeError):
    pass


def find_tool(name: str, override: str | None = None) -> str:
    candidate = override or os.environ.get(f"AEGIS_{name.upper()}") or shutil.which(name)
    if not candidate or (not Path(candidate).exists() and not shutil.which(candidate)):
        raise ToolMissingError(f"{name} was not found; install it or set AEGIS_{name.upper()}")
    return candidate


def tool_version(executable: str) -> str:
    out = subprocess.run([executable, "-version"], capture_output=True, text=True, check=True)
    return out.stdout.splitlines()[0].strip() if out.stdout else "unknown"


def encode_command(
    ffmpeg: str,
    frames_dir: Path,
    output: Path,
    *,
    fps: int,
    first_frame: int,
    frame_count: int,
    crf: int,
    preset: str,
) -> list[str]:
    """H.264 (libx264), yuv420p, constant frame rate, no audio, bit-exact container metadata."""
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-framerate",
        str(fps),
        "-start_number",
        str(first_frame),
        "-i",
        str(frames_dir / "frame_%06d.png"),
        "-frames:v",
        str(frame_count),
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-movflags",
        "+faststart",
        "-an",
        "-map_metadata",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-f",
        "mp4",
        str(output),
    ]


def encode(ffmpeg: str, frames_dir: Path, output: Path, **kwargs: Any) -> list[str]:
    """Encode to a temporary sibling then rename; never replaces an existing ``output``."""
    if output.exists():
        raise FileExistsError(f"{output} already exists; it was not overwritten")
    tmp = output.with_name(f".{output.stem}.partial.mp4")
    if tmp.exists():
        tmp.unlink()  # our own leftover from an interrupted encode, never a finished file
    cmd = encode_command(ffmpeg, frames_dir, tmp, **kwargs)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed ({result.returncode}): {result.stderr.strip()[-2000:]}")
    os.replace(tmp, output)
    return cmd


def probe(ffprobe: str, path: Path) -> dict[str, Any]:
    cmd = [ffprobe, "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()[-2000:]}")
    data: dict[str, Any] = json.loads(result.stdout)
    return data


def full_decode_errors(ffmpeg: str, path: Path) -> str:
    """Decode every frame; return ffmpeg's error output ('' means a clean decode)."""
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        return result.stderr.strip() or f"exit code {result.returncode}"
    return result.stderr.strip()
