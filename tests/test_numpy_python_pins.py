# SPDX-License-Identifier: Apache-2.0
"""Numpy stays on a floor, without freezing the exact release.

This package requires Python >=3.12, and numpy 2.5 requires that same interpreter,
so there is one numpy floor: at least 2.5.4. pyproject and the lock's requires-dist
declare that floor, which is the true minimum and never has to equal the lock. The
locked numpy is at or above the floor, and the installed numpy is the locked one.
Renovate may raise the lock from 2.5.4 without making this test fail.
"""

import json
import re
import sys
import tomllib

import numpy
from packaging.markers import Marker, default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from lpl_go1 import ROOT

# numpy 2.5 requires Python >= 3.12, which is this package's requires-python.
# 2.5.4 is the floor; later 2.5 releases stay acceptable. A floor, not a frozen pin.
FROM_312_FLOOR = Version("2.5.4")
PYTHON_CUT = Version("3.12")
CHECKED_PYTHONS = ("3.12.0", "3.13.1")
ROOT_PACKAGE = "livingproof-unitree-go1"
_PYTHON_VERSION = re.compile(r"(?m)^[ \t]*python-version:\s*['\"]?([^'\"#\s]+)['\"]?\s*$")


def _environment(python_full: str) -> dict[str, str]:
    env = default_environment()
    env["python_full_version"] = python_full
    env["python_version"] = ".".join(python_full.split(".")[:2])
    return env


def _applies(marker: str | Marker | None, env: dict[str, str]) -> bool:
    if marker is None:
        return True
    if not isinstance(marker, Marker):
        marker = Marker(marker)
    return marker.evaluate(env)


def _fork_applies(markers: list[str] | None, env: dict[str, str]) -> bool:
    """A missing marker list is the collapsed single pin: it matches every Python."""
    if not markers:
        return True
    return any(Marker(marker).evaluate(env) for marker in markers)


def _declared_version(specifier: str | SpecifierSet) -> str | None:
    """The version a single declared specifier names (the floor)."""
    parsed = specifier if isinstance(specifier, SpecifierSet) else SpecifierSet(specifier or "")
    specs = list(parsed)
    if len(specs) == 1:
        return specs[0].version
    return None


def _numpy_requirements(dependencies: list[str]) -> list[Requirement]:
    return [Requirement(dep) for dep in dependencies if Requirement(dep).name == "numpy"]


def _selected_versions(dependencies: list[str], python_full: str) -> list[str | None]:
    env = _environment(python_full)
    return [
        _declared_version(req.specifier)
        for req in _numpy_requirements(dependencies)
        if _applies(req.marker, env)
    ]


def numpy_pin_problems(
    dependencies: list[str], packages: list[dict], pythons: tuple[str, ...]
) -> list[str]:
    """Problems when a Python does not get exactly one in-bounds numpy that every source shares."""
    distributions = [pkg for pkg in packages if pkg.get("name") == "numpy" and "version" in pkg]
    roots = [pkg for pkg in packages if pkg.get("name") == ROOT_PACKAGE]
    if len(roots) != 1:
        return [f"expected one {ROOT_PACKAGE} lock entry, found {len(roots)}"]
    declared = [
        item
        for item in roots[0].get("metadata", {}).get("requires-dist", [])
        if item.get("name") == "numpy"
    ]
    problems: list[str] = []
    for python_full in pythons:
        env = _environment(python_full)
        where = f"Python {python_full}"
        pinned = _selected_versions(dependencies, python_full)
        if len(pinned) != 1 or pinned[0] is None:
            problems.append(f"{where} pyproject selects {pinned}, expected exactly one numpy pin")
            continue
        version = pinned[0]
        required = [
            _declared_version(item.get("specifier") or "")
            for item in declared
            if _applies(item.get("marker"), env)
        ]
        if required != [version]:
            problems.append(f"{where} requires-dist is {required}, pyproject pin is {version}")
        locked = [
            pkg["version"]
            for pkg in distributions
            if _fork_applies(pkg.get("resolution-markers"), env)
        ]
        if len(locked) != 1:
            problems.append(f"{where} locked numpy is {locked}, expected exactly one")
            continue
        if Version(locked[0]) < Version(version):
            problems.append(
                f"{where} locked numpy {locked[0]} is below the pyproject floor {version}"
            )
        parsed = Version(locked[0])
        version = locked[0]
        if Version(python_full) < PYTHON_CUT:
            problems.append(f"{where} is below the {PYTHON_CUT} requires-python")
        elif parsed < FROM_312_FLOOR:
            problems.append(f"{where} numpy {version} is below the {FROM_312_FLOOR} floor")
    return problems


def _project_dependencies() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return project["project"]["dependencies"]


def _lock_packages() -> list[dict]:
    return tomllib.loads((ROOT / "uv.lock").read_text())["package"]


def _pythons_under_test() -> tuple[str, ...]:
    running = ".".join(str(part) for part in sys.version_info[:3])
    if running in CHECKED_PYTHONS:
        return CHECKED_PYTHONS
    return (*CHECKED_PYTHONS, running)


def test_each_python_gets_one_numpy_pin_and_sources_agree():
    dependencies = _project_dependencies()
    packages = _lock_packages()
    pythons = _pythons_under_test()
    assert numpy_pin_problems(dependencies, packages, pythons) == []
    running = ".".join(str(part) for part in sys.version_info[:3])
    floor = _selected_versions(dependencies, running)[0]
    env = _environment(running)
    locked = [
        pkg["version"]
        for pkg in packages
        if pkg.get("name") == "numpy"
        and "version" in pkg
        and _fork_applies(pkg.get("resolution-markers"), env)
    ]
    assert numpy.__version__ == locked[0]
    assert Version(floor) <= Version(numpy.__version__)


def _synthetic_lock(floor: str, locked: str) -> tuple[list[str], list[dict]]:
    """One unmarked numpy floor and a lock that resolves ``locked`` for every Python."""
    packages = [
        {"name": "numpy", "version": locked},
        {
            "name": ROOT_PACKAGE,
            "metadata": {"requires-dist": [{"name": "numpy", "specifier": f">={floor}"}]},
        },
    ]
    return [f"numpy>={floor}"], packages


def test_a_lock_above_its_floor_passes_and_one_below_is_refused():
    """The floor is a minimum: a newer lock is fine, a lock under the floor is not."""
    python = ("3.12.0",)
    assert numpy_pin_problems(*_synthetic_lock("2.5.4", "2.5.9"), python) == []
    problems = numpy_pin_problems(*_synthetic_lock("2.5.4", "2.5.3"), python)
    assert any("below the pyproject floor 2.5.4" in problem for problem in problems), problems


def test_renovate_does_not_cap_numpy_below_the_floor():
    """The old rule kept a Python <3.12 line on numpy 2.4. This package no longer has that line."""
    config = json.loads((ROOT / "renovate.json").read_text())
    for rule in config.get("packageRules", []):
        if "numpy" in rule.get("matchPackageNames", []):
            assert rule.get("allowedVersions") != "<2.5"


def test_a_numpy_floor_below_2_5_4_is_refused_on_supported_pythons():
    """Collapsing onto a pre-3.12 numpy release misses the floor on every supported Python."""
    below = "2.4.6"
    assert Version(below) < FROM_312_FLOOR
    packages = [
        {"name": "numpy", "version": below},
        {
            "name": ROOT_PACKAGE,
            "metadata": {"requires-dist": [{"name": "numpy", "specifier": f">={below}"}]},
        },
    ]
    problems = numpy_pin_problems([f"numpy>={below}"], packages, CHECKED_PYTHONS)
    assert [problem.split()[1] for problem in problems] == ["3.12.0", "3.13.1"]
    floor = f"numpy {below} is below the {FROM_312_FLOOR} floor"
    assert all(floor in problem for problem in problems)


def test_workflow_python_versions_agree():
    found: dict[str, list[str]] = {}
    workflows = ROOT / ".github" / "workflows"
    for path in sorted(workflows.glob("*.y*ml")):
        text = path.read_text()
        versions = _PYTHON_VERSION.findall(text)
        if "setup-python" in text:
            assert versions, f"{path.name} uses setup-python without python-version"
        if versions:
            found[path.name] = versions
    assert found
    values = {version for versions in found.values() for version in versions}
    assert len(values) == 1, found
