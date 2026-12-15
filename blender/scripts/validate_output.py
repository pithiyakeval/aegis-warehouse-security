"""Validate a generated synthetic dataset directory (run with the project venv's Python).

    python blender/scripts/validate_output.py datasets/synthetic/SYN-001 \
        --expect-frames 900 --expect-fps 30 --expect-size 1920x1080

Checks the ground truth against the JSON Schema and the semantic rules (unique ids,
resolvable references, complete frame ranges, timestamps that agree with frame numbers,
normalised boxes, zone membership and security rules recomputed from positions), every
PNG frame, the MP4 (ffprobe: codec, size, rate, decoded frame count, duration; plus a full
decode). ``--compare OTHER.json`` checks that two ground-truth exports are byte-identical
(determinism). Read-only: it never modifies the dataset. Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aegis_synth import video as videotools
from aegis_synth.validation import (
    Report,
    check_probe,
    compare_deterministic,
    load_schema,
    validate_frames,
    validate_ground_truth,
)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dataset_dir", type=Path)
    p.add_argument("--expect-frames", type=int)
    p.add_argument("--expect-fps", type=int)
    p.add_argument("--expect-size", help="WIDTHxHEIGHT, e.g. 1920x1080")
    p.add_argument("--compare", type=Path, help="another ground_truth.json that must be byte-identical")
    p.add_argument("--skip-video", action="store_true", help="only validate the ground truth and frames")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = p.parse_args(argv)

    root = args.dataset_dir
    rep = Report()
    gt_path = root / "ground_truth.json"
    if not rep.add("ground_truth_exists", gt_path.is_file(), str(gt_path)):
        return _finish(rep, args.json)
    gt_bytes = gt_path.read_bytes()
    gt = json.loads(gt_bytes.decode("utf-8"))
    expected: dict[str, object] = {}
    if args.expect_frames is not None:
        expected["frame_count"] = args.expect_frames
    if args.expect_fps is not None:
        expected["fps"] = args.expect_fps
    if args.expect_size:
        w, h = (int(v) for v in args.expect_size.lower().split("x"))
        expected.update(width_px=w, height_px=h)
    if args.expect_frames is not None and args.expect_fps is not None:
        expected["duration_s"] = args.expect_frames / args.expect_fps
    rep.extend(validate_ground_truth(gt, schema=load_schema(), expected=expected))
    if args.compare:
        rep.extend(compare_deterministic(gt_bytes, args.compare.read_bytes()))
    v = gt.get("video", {})
    if {"first_frame", "last_frame", "width_px", "height_px"} <= v.keys():
        rep.extend(
            validate_frames(
                root / v.get("frames_directory", "frames"),
                first=v["first_frame"],
                last=v["last_frame"],
                width=v["width_px"],
                height=v["height_px"],
            )
        )
    if not args.skip_video:
        mp4 = root / v.get("file", "source.mp4")
        if rep.add("video_exists", mp4.is_file(), str(mp4)):
            probe = videotools.probe(videotools.find_tool("ffprobe"), mp4)
            rep.extend(
                check_probe(
                    probe,
                    width=v["width_px"],
                    height=v["height_px"],
                    fps=v["fps"],
                    frame_count=v["frame_count"],
                )
            )
            errors = videotools.full_decode_errors(videotools.find_tool("ffmpeg"), mp4)
            rep.add("video_decodes_cleanly", not errors, errors[:300])
    return _finish(rep, args.json)


def _finish(rep: Report, as_json: bool) -> int:
    if as_json:
        print(json.dumps(rep.as_dict(), indent=2))
    else:
        for c in rep.checks:
            print(
                f"{'PASS' if c['ok'] else 'FAIL'}  {c['check']}"
                + (f"  ({c['detail']})" if c["detail"] else "")
            )
        print(
            f"\n{'ALL CHECKS PASSED' if rep.ok else 'VALIDATION FAILED'}: "
            f"{rep.as_dict()['passed']} passed, {len(rep.failures)} failed"
        )
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
