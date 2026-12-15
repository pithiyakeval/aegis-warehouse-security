"""Ground-truth assembly, derived events, security rules and the validator.

The samples come from a TEST STAND-IN (plan poses + nominal boxes), not from Blender: these
tests exercise the document logic, not the rendered scene.
"""

from __future__ import annotations

import copy
import json

import pytest
from aegis_synth.ground_truth import build_ground_truth, derive_events
from aegis_synth.outputs import canonical_json
from aegis_synth.validation import compare_deterministic, validate_ground_truth
from jsonschema import Draft202012Validator
from synth_helpers import STAND_IN_PROVENANCE

FULL = {"frame_count": 900, "fps": 30, "width_px": 1920, "height_px": 1080, "duration_s": 30.0}


def _failed(report):
    return {c["check"] for c in report.checks if not c["ok"]}


def test_schema_file_is_a_valid_draft_2020_12_schema(schema):
    Draft202012Validator.check_schema(schema)


def test_stand_in_ground_truth_passes_schema_and_semantic_validation(stand_in_ground_truth, schema):
    report = validate_ground_truth(stand_in_ground_truth, schema=schema, expected=FULL)
    assert report.ok, report.failures


def test_document_identity_and_honesty_fields(stand_in_ground_truth):
    gt = stand_in_ground_truth
    assert gt["source_type"] == "SYNTHETIC"
    assert gt["coordinate_system"]["geographic"] is False
    assert gt["expected_outcome"]["incident_count"] == 0
    assert gt["expected_outcome"]["security_violations"] == 0
    assert gt["expected_outcome"]["false_positive_test"] is True
    assert gt["expected_outcome"]["measured_security_violations"] == 0
    keys = set()

    def walk(node):
        if isinstance(node, dict):
            keys.update(k.lower() for k in node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(gt)
    banned = {
        "confidence",
        "confidences",
        "score",
        "scores",
        "detection",
        "detections",
        "detector",
        "latitude",
        "longitude",
        "lat",
        "lon",
        "lng",
        "gps",
        "geo",
    }
    assert not keys & banned
    assert not {k for k in keys if "confidence" in k or "detection" in k or "gps" in k}
    assert {
        "seed",
        "scenario_sha256",
        "plan_sha256",
        "blender_version",
        "asset_manifest",
        "script_version",
    } <= gt["provenance"].keys()


def test_tracks_cover_every_frame_with_matching_timestamps(stand_in_ground_truth):
    for track in stand_in_ground_truth["tracks"]:
        frames = track["frames"]
        assert [f["frame"] for f in frames] == list(range(1, 901))
        assert all(f["t_s"] == pytest.approx((f["frame"] - 1) / 30, abs=1e-6) for f in frames)


def test_derived_events_describe_the_normal_activity(stand_in_ground_truth):
    events = stand_in_ground_truth["events"]
    by_type = {}
    for e in events:
        by_type.setdefault(e["type"], []).append(e)
    entry = [e for e in by_type["SITE_ENTRY"] if e["object_ids"] == ["V-02"]]
    assert len(entry) == 1 and 150 < entry[0]["start_frame"] < 300
    parked = [e for e in by_type["VEHICLE_PARKED"] if e["object_ids"] == ["V-02"]]
    assert len(parked) == 1 and parked[0]["area_id"] == "P-04" and parked[0]["end_frame"] == 900
    docked = [e for e in by_type["VEHICLE_AT_LOADING_BAY"] if e["object_ids"] == ["V-01"]]
    assert docked == [{**docked[0], "area_id": "BAY-1-STAND", "start_frame": 1, "end_frame": 900}]
    assert {tuple(e["object_ids"]) for e in by_type["PERSON_WALKING"]} == {("W-01",), ("W-02",)}
    assert not [e for e in by_type["ZONE_PRESENCE"] if e["zone_id"] == "ZONE-D"]
    assert [e["event_id"] for e in events] == [f"EV-{i:04d}" for i in range(1, len(events) + 1)]
    assert all(e["basis"] == "derived_from_tracks" for e in events)


def test_ground_truth_assembly_is_deterministic(full_plan, stand_in_sampler, stand_in_ground_truth):
    samples = stand_in_sampler(full_plan)
    again = build_ground_truth(
        plan=full_plan,
        camera_samples=samples["camera"],
        object_samples=samples["objects"],
        render={"engine": "TEST-STAND-IN"},
        provenance=STAND_IN_PROVENANCE,
    )
    a, b = canonical_json(stand_in_ground_truth).encode(), canonical_json(again).encode()
    assert compare_deterministic(a, b).ok


def test_a_restricted_zone_entry_is_counted_as_a_violation(full_plan, stand_in_sampler):
    samples = stand_in_sampler(full_plan)
    for row in samples["objects"]["W-02"][300:330]:
        row["position"] = [36.0, 12.0, 0.0]  # inside ZONE-D
    gt = build_ground_truth(
        plan=full_plan,
        camera_samples=samples["camera"],
        object_samples=samples["objects"],
        render={},
        provenance=STAND_IN_PROVENANCE,
    )
    assert gt["expected_outcome"]["measured_security_violations"] == 1
    report = validate_ground_truth(gt, expected=FULL)
    assert _failed(report) == {"security_violations_as_expected"}


def _mutated(gt, mutate):
    doc = copy.deepcopy(gt)
    mutate(doc)
    return doc


@pytest.mark.parametrize(
    ("mutate", "expected_failure"),
    [
        (lambda d: d["objects"].append(copy.deepcopy(d["objects"][0])), "unique_objects_ids"),
        (lambda d: d["tracks"][0].__setitem__("object_id", "W-99"), "object_track_refs"),
        (lambda d: d["tracks"][1]["frames"][10].__setitem__("t_s", 0.5), "T-W-02:timestamps"),
        (lambda d: d["tracks"][2]["frames"].pop(), "T-V-01:frames_complete"),
        (lambda d: d["camera"]["poses"].pop(450), "camera_poses_cover_every_frame"),
        (lambda d: d["events"][0].__setitem__("end_frame", 950), "events_consistent"),
        (lambda d: d["events"][0].__setitem__("zone_id", "ZONE-Q"), "events_consistent"),
        (
            lambda d: d["tracks"][0]["frames"][0].__setitem__("zone_ids", ["ZONE-D"]),
            "zone_membership_recomputes",
        ),
        (lambda d: d["security_checks"][0].__setitem__("violations", 2), "security_checks_recompute"),
    ],
)
def test_semantic_validation_catches_corruption(stand_in_ground_truth, mutate, expected_failure):
    report = validate_ground_truth(_mutated(stand_in_ground_truth, mutate), expected=FULL)
    assert expected_failure in _failed(report)


def test_box_rules_are_enforced(stand_in_ground_truth):
    frame_with_box = next(f for f in stand_in_ground_truth["tracks"][0]["frames"] if f["bbox"])
    index = stand_in_ground_truth["tracks"][0]["frames"].index(frame_with_box)

    def inverted(d):
        f = d["tracks"][0]["frames"][index]
        f["bbox"] = [f["bbox"][2], f["bbox"][1], f["bbox"][0], f["bbox"][3]]

    def flag_without_box(d):
        f = d["tracks"][0]["frames"][index]
        f["bbox"] = None

    for mutate in (inverted, flag_without_box):
        assert "T-W-01:bboxes_normalised" in _failed(
            validate_ground_truth(_mutated(stand_in_ground_truth, mutate))
        )


def _trimmed(gt, frames=30):
    """Same structure, fewer frames: the schema checks shape, so this keeps the test fast."""
    doc = copy.deepcopy(gt)
    doc["camera"]["poses"] = doc["camera"]["poses"][:frames]
    for track in doc["tracks"]:
        track["frames"] = track["frames"][:frames]
    return doc


def test_schema_rejects_out_of_range_boxes_and_gps_claims(stand_in_ground_truth, schema):
    small = _trimmed(stand_in_ground_truth)
    assert "schema" not in _failed(validate_ground_truth(small, schema=schema))

    def big_box(d):
        f = next(f for f in d["tracks"][0]["frames"] if f["bbox"])
        f["bbox"][2] = 1.2

    for mutate in (
        big_box,
        lambda d: d["coordinate_system"].__setitem__("geographic", True),
        lambda d: d.__setitem__("source_type", "RECORDED"),
        lambda d: d["tracks"][0]["frames"][0].__setitem__("confidence", 0.9),
    ):
        report = validate_ground_truth(_mutated(small, mutate), schema=schema)
        assert _failed(report) == {"schema"}


def test_expected_profile_mismatch_is_reported(stand_in_ground_truth):
    report = validate_ground_truth(stand_in_ground_truth, expected={**FULL, "fps": 15})
    assert _failed(report) == {"expected_fps"}


def test_events_are_rederived_identically(full_plan, stand_in_ground_truth):
    from aegis_synth.zones import region_from_dict

    def raw(d):
        return {
            "id": d["id"],
            "name": d["name"],
            "kind": d["kind"],
            "restricted": d["restricted"],
            "polygons": d["polygons_xy_m"],
        }

    zones = [region_from_dict(raw(z)) for z in stand_in_ground_truth["zones"]]
    areas = [region_from_dict(raw(a)) for a in stand_in_ground_truth["areas"]]
    again = derive_events(full_plan, stand_in_ground_truth["tracks"], zones, areas)
    assert json.dumps(again, sort_keys=True) == json.dumps(stand_in_ground_truth["events"], sort_keys=True)


def test_visibility_method_states_what_it_does_not_measure():
    from aegis_synth.ground_truth import VISIBILITY_METHOD

    text = " ".join(VISIBILITY_METHOD["not_measured"]).lower()
    assert "self-occlusion" in text
    assert "truncation" in text
    assert VISIBILITY_METHOD["sampled_vertices_max"] == 24
    assert any("1/n" in item for item in VISIBILITY_METHOD["limitations"])
