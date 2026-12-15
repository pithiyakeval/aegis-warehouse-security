"""Structural PNG validation with the standard library only (usable inside Blender).

A frame counts as complete only if it has the PNG signature, a well-formed IHDR, every
chunk's CRC matches, the image data decompresses to the exact size the header implies, and
the file ends with IEND. A frame truncated by an interrupted render fails at least one of
these, so resumable rendering can trust :func:`inspect_png` to tell finished frames apart.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}  # colour type -> samples per pixel


@dataclass(frozen=True)
class PngInfo:
    ok: bool
    width: int = 0
    height: int = 0
    bit_depth: int = 0
    color_type: int = 0
    error: str = ""


def inspect_png_bytes(data: bytes, *, decode: bool = True) -> PngInfo:
    if not data.startswith(PNG_SIGNATURE):
        return PngInfo(False, error="missing PNG signature")
    pos = len(PNG_SIGNATURE)
    width = height = bit_depth = color_type = interlace = 0
    seen_ihdr = seen_iend = False
    idat = bytearray()
    while pos < len(data):
        if pos + 8 > len(data):
            return PngInfo(False, error="truncated chunk header")
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        end = pos + 8 + length + 4
        if end > len(data):
            return PngInfo(False, error=f"truncated {ctype!r} chunk")
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            return PngInfo(False, error=f"CRC mismatch in {ctype!r} chunk")
        if not seen_ihdr:
            if ctype != b"IHDR" or length != 13:
                return PngInfo(False, error="first chunk is not a valid IHDR")
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if width == 0 or height == 0 or color_type not in _CHANNELS:
                return PngInfo(False, error="invalid IHDR values")
            seen_ihdr = True
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            seen_iend = True
            pos = end
            break
        pos = end
    if not seen_iend:
        return PngInfo(False, width, height, bit_depth, color_type, error="missing IEND chunk")
    if pos != len(data):
        return PngInfo(False, width, height, bit_depth, color_type, error="data after IEND")
    if not idat:
        return PngInfo(False, width, height, bit_depth, color_type, error="no image data")
    if decode:
        try:
            raw = zlib.decompress(bytes(idat))
        except zlib.error as exc:
            return PngInfo(False, width, height, bit_depth, color_type, error=f"image data: {exc}")
        if interlace == 0:
            row_bytes = (width * _CHANNELS[color_type] * bit_depth + 7) // 8
            if len(raw) != height * (row_bytes + 1):
                return PngInfo(
                    False,
                    width,
                    height,
                    bit_depth,
                    color_type,
                    error="decompressed size does not match the header",
                )
    return PngInfo(True, width, height, bit_depth, color_type)


def inspect_png(path: str | Path, *, decode: bool = True) -> PngInfo:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        return PngInfo(False, error=f"unreadable: {exc}")
    return inspect_png_bytes(data, decode=decode)


def is_complete_frame(path: str | Path, width: int, height: int) -> bool:
    info = inspect_png(path)
    return info.ok and info.width == width and info.height == height


def frame_filename(frame: int) -> str:
    return f"frame_{frame:06d}.png"
