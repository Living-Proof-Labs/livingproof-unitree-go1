# SPDX-License-Identifier: Apache-2.0
"""This repository does not select a world or a scenario.

No recorded scenario evidence is stored here, so there is no legacy reader and
the allowlist is empty. The playground reference trace is a controller rollout,
not scenario evidence. This file is excluded from the name search because it
contains the search terms.

manifest.json may declare support with the id walk-hallway. That declaration is
not a selection, and tests/test_supported_scenarios.py checks it. The name search
skips that test because the test names the ids. The verify job's trial document
under verifier/ names hallway-open; tests/test_verify_job.py checks that document.
The provider still does not select a world.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = Path(__file__)
# The declaration test names the ids on purpose. The manifest may contain only
# the declared ids, which are removed before the name search.
SKIP_NAME_SEARCH = {
    GUARD.resolve(),
    (ROOT / "tests/test_supported_scenarios.py").resolve(),
    # The verify job's trial document names the world. The provider does not.
    (ROOT / "tests/test_verify_job.py").resolve(),
    # Packaged scenario verification configs and manual workflow test (#241).
    (ROOT / "tests/test_scenarios_workflow.py").resolve(),
}
DECLARED_ID = {
    "manifest.json": (
        '"walk-hallway"',
        '"walk-corner"',
        '"walk-corner-left"',
        '"walk-corner-right"',
        '"walk-hallway-coaming-step-over"',
        '"walk-hallway-threshold-5cm"',
        '"walk-hallway-threshold-15cm"',
        '"walk-hallway-doorway-90cm"',
        '"walk-hallway-doorway-80cm"',
        '"walk-hallway-watertight-doorway"',
    )
}
# Names of scenarios and worlds. The search is case-insensitive.
NAMES = re.compile(r"hallway|walk-hallway|hallway-open|corner", re.IGNORECASE)
SELECTING_KEYS = {"world", "worlds", "scenario"}
LEGACY_EVIDENCE: tuple[str, ...] = ()
SKIP_DIRS = {
    ".git",
    ".cache",
    ".venv",
    ".venv-docs",
    "artifacts",
    "downloads",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}
BINARY_SUFFIXES = {".mcap", ".npz", ".stl", ".png", ".jpg", ".gif", ".webp", ".pyc"}


def _legacy(path: Path) -> bool:
    relative = path.relative_to(ROOT).as_posix()
    return relative in LEGACY_EVIDENCE or any(
        relative.startswith(allowed.rstrip("/") + "/") for allowed in LEGACY_EVIDENCE
    )


def _tracked_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if path.suffix in BINARY_SUFFIXES:
            continue
        yield path


def test_scenario_and_world_names_stay_out_of_the_package():
    assert LEGACY_EVIDENCE == ()
    offenders = []
    for path in _tracked_files():
        if path.resolve() in SKIP_NAME_SEARCH or _legacy(path):
            continue
        relative = path.relative_to(ROOT).as_posix()
        # verifier/ is the trial the verify job runs, checked by tests/test_verify_job.py.
        if relative.startswith("verifier/"):
            continue
        if NAMES.search(path.name):
            offenders.append(relative)
            continue
        text = path.read_text(encoding="utf-8", errors="strict")
        declared = DECLARED_ID.get(relative)
        for scenario in declared or ():
            text = text.replace(scenario, "")
        if NAMES.search(text):
            offenders.append(relative)
    assert offenders == []


def _keys(value, found: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            found.append(str(key))
            _keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _keys(item, found)


def test_pins_runner_and_locks_have_no_world_or_scenario_keys():
    assert not (ROOT / "verification.lock.json").exists()
    documents = [ROOT / "pins.json", ROOT / "runner.json", *ROOT.glob("*.lock.json")]
    documents += list(ROOT.glob("**/*.lock.json"))
    seen = set()
    for path in documents:
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if not path.is_file() or path in seen:
            continue
        seen.add(path)
        found: list[str] = []
        _keys(json.loads(path.read_text(encoding="utf-8")), found)
        selected = sorted(SELECTING_KEYS.intersection(found))
        assert selected == [], f"{path.relative_to(ROOT)} has {selected}"


def test_workflows_do_not_take_a_world_or_scenario():
    workflow_dir = ROOT / ".github/workflows"
    assert workflow_dir.is_dir()
    for path in sorted(workflow_dir.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        assert NAMES.search(text) is None, path.name
        found_keys = []
        for line in text.splitlines():
            stripped = line.split("#", 1)[0]
            match = re.match(r"^\s*-?\s*(world|worlds|scenario|scenarios)\s*:", stripped)
            if match:
                found_keys.append(match.group(1))
        if path.name == "scenarios.yml":
            # Only the workflow_dispatch input, plan output, and verify matrix keys (#241).
            assert found_keys == ["scenario", "scenarios", "scenario"], f"{path.name}: {found_keys}"
            continue
        assert found_keys == [], f"{path.name}: {found_keys}"
