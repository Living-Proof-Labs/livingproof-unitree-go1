# SPDX-License-Identifier: Apache-2.0
"""The legacy MuJoCo adapter is gone, and this package does not depend on the simulator.

The ``go1`` provider owns the model, the policy and the asset pins. Physics and
world translation stay with the simulator that loads the robot by name. These
checks fail if the 3.x adapter, its helpers, or a ``livingproof-sim-mujoco``
requirement come back. ``mujoco`` may remain a dev test tool. No check asserts
an exact dependency version.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import tomllib

import pytest
from packaging.requirements import Requirement

from lpl_go1 import ROOT

LEGACY_MODULES = (
    "adapter.py",
    "scene.py",
    "profiles.py",
    "route.py",
    "measure.py",
    "playground_reference.py",
)
SIMULATOR = "livingproof-sim-mujoco"
# Physics libraries stay off the robot runtime. mujoco may remain a dev test tool.
SIMULATOR_ONLY = ("mujoco", "livingproof-sim", SIMULATOR)


def _project() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _requirement_names(items: list[str]) -> list[str]:
    return [Requirement(item).name for item in items]


@pytest.mark.parametrize("name", LEGACY_MODULES)
def test_legacy_module_stays_deleted(name: str):
    """Restoring the file, even empty, fails. Git history keeps the old module."""
    assert not (ROOT / "src" / "lpl_go1" / name).exists()
    assert importlib.util.find_spec(f"lpl_go1.{name.removesuffix('.py')}") is None


def test_the_simulator_is_not_a_project_dependency():
    """Runtime and dev dependencies omit the simulator. A range or an exact pin both fail.

    The recorded MuJoCo run uses the simulator already in the livingproof image.
    This package does not pull one in.
    """
    project = _project()
    runtime = project["project"]["dependencies"]
    dev = project["dependency-groups"]["dev"]
    assert SIMULATOR not in _requirement_names(runtime)
    assert SIMULATOR not in _requirement_names(dev)
    assert not any(SIMULATOR in item for item in (*runtime, *dev))
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = [package["name"] for package in lock["package"]]
    assert SIMULATOR not in locked


def test_simulator_only_packages_stay_out_of_runtime_dependencies():
    """mujoco stays a dev-only test tool; the robot runtime never requires a simulator."""
    runtime = _requirement_names(_project()["project"]["dependencies"])
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    (package,) = [item for item in lock["package"] if item["name"] == "livingproof-unitree-go1"]
    locked_runtime = [dep["name"] for dep in package.get("dependencies", [])]
    for name in SIMULATOR_ONLY:
        assert name not in runtime
        assert name not in locked_runtime


def test_the_distribution_check_refuses_simulator_packages():
    """The clean archive install fails if a simulator package is installed beside the provider."""
    script = (ROOT / "tools/check_python_distributions.sh").read_text(encoding="utf-8")
    refusal = script.split("for name in (", 1)[1].split(")", 1)[0]
    assert "PackageNotFoundError" in script
    for name in SIMULATOR_ONLY:
        assert f'"{name}"' in refusal


def test_there_is_no_legacy_adapter_entry_point():
    """``[tool.livingproof] adapter`` and ``lpl_go1.adapter`` are not how the robot loads."""
    project = _project()
    assert "livingproof" not in project.get("tool", {})
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "lpl_go1.adapter" not in text
    assert "tool.livingproof" not in text


def test_manifest_names_the_provider_factory():
    """The required manifest entry point is the provider factory, not the deleted adapter."""
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["adapter"]["entry_point"]
    assert entry == "lpl_go1.robot:make_robot"
    module_name, attribute = entry.split(":")
    assert callable(getattr(importlib.import_module(module_name), attribute))


def test_package_modules_do_not_import_the_simulator():
    """No module under ``src/lpl_go1`` imports ``livingproof_sim_mujoco`` or ``livingproof_sim``."""
    package = ROOT / "src" / "lpl_go1"
    offenders = []
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                root = module.split(".", 1)[0]
                if root in {"livingproof_sim_mujoco", "livingproof_sim"}:
                    offenders.append(f"{path.relative_to(package)}: {module}")
    assert offenders == []
