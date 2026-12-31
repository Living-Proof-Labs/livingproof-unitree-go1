# SPDX-License-Identifier: Apache-2.0
"""The robot manifest declares the scenarios this package records support for.

robot-capability-specs v2.3.0 (57317e6) puts that list on
livingproof-robot-manifest/0.1. This file is excluded from the scenario-name
search because it contains those ids. The provider does not drive them.
"""

import hashlib
import json
from importlib.resources import files

from jsonschema import Draft202012Validator

from lpl_go1 import ROOT

ROBOT_MANIFEST_SCHEMA = "robot-manifest.schema.json"


def test_manifest_declares_walk_hallway_and_walk_corner():
    """walk-hallway and walk-corner, and the field validates against the packaged spec."""
    problems = []
    path = ROOT / "manifest.json"
    if not path.is_file():
        problems.append("manifest.json is missing")
        manifest = None
    else:
        text = path.read_text()
        manifest = json.loads(text)
        scenarios = manifest.get("scenarios")
        expected_scenarios = [
            "walk-hallway",
            "walk-corner",
            "walk-corner-left",
            "walk-corner-right",
            "walk-hallway-coaming-step-over",
            "walk-hallway-threshold-5cm",
            "walk-hallway-threshold-15cm",
            "walk-hallway-doorway-90cm",
            "walk-hallway-doorway-80cm",
            "walk-hallway-watertight-doorway",
            "climb-stairs-straight",
            "descend-stairs-straight",
            "walk-ramp-ada-incline",
            "walk-ramp-ada-decline",
            "walk-ramp-industrial-incline",
            "hold-ramp-industrial-slope",
            "walk-floor-uneven",
        ]
        if scenarios != expected_scenarios:
            problems.append(
                f"scenarios is {scenarios!r}, expected historical plus left/right, Phase A, "
                "and Phase B declarations"
            )
    groups = json.loads((ROOT / "pins.json").read_text())["groups"]
    if "specs" in groups or any(
        "living-proof-labs/robot-capability-specs"
        in str(group.get("repository", "")).strip().lower().removesuffix("/").removesuffix(".git")
        for group in groups.values()
    ):
        problems.append(
            "pins.json must not retain a robot-capability-specs group; read robot schemas "
            "from livingproof-scenario-parameters instead"
        )
    elif manifest is not None:
        schema_path = files("livingproof_scenario_parameters").joinpath(
            "robots", ROBOT_MANIFEST_SCHEMA
        )
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        if schema.get("title") != "livingproof-robot-manifest/0.1":
            problems.append(f"schema title is {schema.get('title')!r}")
        if "scenarios" not in schema.get("properties", {}):
            problems.append("packaged robot-manifest schema has no scenarios field")
        else:
            errors = sorted(Draft202012Validator(schema).iter_errors(manifest), key=str)
            if errors:
                problems.append(
                    "manifest does not match robot-manifest.schema.json: "
                    + "; ".join(e.message for e in errors[:5])
                )
    assert problems == []


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Published configuration versions. A byte change needs a new version and a new digest here.
# playground 1.0.0 is the file at main b89bfa5.
PUBLISHED_CONFIGURATION = {
    ("configurations/playground.json", "1.0.0"): (
        "07bcbab38570ddb1c76c8508916298f2dc633be1543a78af7971bec338d6f930"
    ),
}


def test_a_configuration_version_keeps_one_digest():
    """A profile version is one file. playground 1.0.0 keeps the published digest.

    robot-capability-specs v2.3.0: any change to a configuration profile changes its
    sha256 and needs a new version. The manifest cites that version and sha256, and
    its assets match pins.json. The check uses the recorded digest so a shallow
    checkout can run it.
    """
    manifest = json.loads((ROOT / "manifest.json").read_text())
    problems = []
    profile_path = manifest["profile"]["path"]
    profile_bytes = (ROOT / profile_path).read_bytes()
    if _sha256(profile_bytes) != manifest["profile"]["sha256"]:
        problems.append(f"{profile_path} sha256 differs from the manifest")
    for item in manifest["configurations"]:
        path = item["path"]
        current = json.loads((ROOT / path).read_text())
        file_bytes = (ROOT / path).read_bytes()
        digest = _sha256(file_bytes)
        if current["version"] != item["version"]:
            problems.append(
                f"{path} version is {current['version']}, manifest says {item['version']}"
            )
        if digest != item["sha256"]:
            problems.append(f"{path} sha256 differs from the manifest")
        published = PUBLISHED_CONFIGURATION.get((path, current["version"]))
        if published is not None and digest != published:
            problems.append(
                f"{path} version {current['version']} changed bytes without a new version"
            )
    pins = json.loads((ROOT / "pins.json").read_text())["groups"]
    expected = []
    for name, group in pins.items():
        for path, entry in group["files"].items():
            expected.append(
                {
                    "group": name,
                    "repository": group["repository"],
                    "commit": group["commit"],
                    "path": path,
                    "sha256": entry["sha256"],
                    "bytes": entry["bytes"],
                }
            )
    if manifest["assets"] != expected:
        problems.append("manifest assets differ from pins.json")
    assert problems == []
