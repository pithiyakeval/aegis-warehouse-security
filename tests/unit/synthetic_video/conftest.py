"""Fixtures for the synthetic drone-video generator's pure-Python core (no Blender needed)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = REPO_ROOT / "blender" / "scripts"
SCENARIO = REPO_ROOT / "blender" / "scenarios" / "syn_001_normal_patrol.yaml"
for _path in (SCRIPTS_DIR, Path(__file__).resolve().parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from aegis_synth.planner import build_plan  # noqa: E402
from aegis_synth.scenario import Scenario, load_scenario  # noqa: E402
from synth_helpers import STAND_IN_PROVENANCE, make_png, stand_in_samples  # noqa: E402


@pytest.fixture(scope="session")
def scenario() -> Scenario:
    return load_scenario(SCENARIO)


@pytest.fixture(scope="session")
def full_plan(scenario: Scenario) -> dict[str, Any]:
    return build_plan(scenario, "full")


@pytest.fixture(scope="session")
def preview_plan(scenario: Scenario) -> dict[str, Any]:
    return build_plan(scenario, "preview")


@pytest.fixture(scope="session")
def schema() -> dict[str, Any]:
    from aegis_synth.validation import load_schema

    return load_schema()


@pytest.fixture(scope="session")
def stand_in_ground_truth(full_plan: dict[str, Any]) -> dict[str, Any]:
    """Ground truth assembled from the TEST STAND-IN samples (see stand_in_samples)."""
    from aegis_synth.ground_truth import build_ground_truth

    samples = stand_in_samples(full_plan)
    return build_ground_truth(
        plan=full_plan,
        camera_samples=samples["camera"],
        object_samples=samples["objects"],
        render={"engine": "TEST-STAND-IN"},
        provenance=STAND_IN_PROVENANCE,
    )


@pytest.fixture
def png_factory():
    return make_png


@pytest.fixture(scope="session")
def stand_in_sampler():
    return stand_in_samples
