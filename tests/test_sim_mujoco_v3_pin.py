# SPDX-License-Identifier: Apache-2.0
"""The sim-mujoco v3 pin and its --lock contract, checked against the installed release.

Vera's review checks, automated: pyproject, uv.lock and the installed package name the
same registry-backed v3 release, and the installed release's evidence and ``walk stand`` commands
refuse to run without ``--lock``.
"""

import importlib.metadata
import re
import subprocess
import sys
import tomllib

from lpl_go1 import ROOT

ADAPTER = "lpl_go1.adapter:ROBOT"
NAME = "livingproof-sim-mujoco"


def test_pyproject_lock_and_installed_release_agree_on_registry_v3():
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text())
    (requirement,) = [x for x in manifest["project"]["dependencies"] if x.startswith(NAME)]
    # The <4 cap keeps v4, which drops the robot and media code (sim-mujoco #380), out.
    floor = re.fullmatch(r"livingproof-sim-mujoco\[media\]>=(3\.\d+\.\d+),<4", requirement)
    assert floor, requirement
    assert NAME not in manifest.get("tool", {}).get("uv", {}).get("sources", {})
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    (package,) = [p for p in lock["package"] if p["name"] == NAME]
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    version = package["version"]
    assert re.fullmatch(r"3\.\d+\.\d+", version), version
    assert tuple(map(int, version.split("."))) >= tuple(map(int, floor[1].split(".")))
    assert importlib.metadata.version(NAME) == version
    assert "media" in package["optional-dependencies"]
    assert package["wheels"]
    for artifact in [package["sdist"], *package["wheels"]]:
        assert artifact["url"].startswith("https://files.pythonhosted.org/packages/")
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["hash"])


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", *args], capture_output=True, text=True, timeout=120, cwd=ROOT
    )


def test_installed_stand_command_requires_lock():
    result = _run("livingproof_sim_mujoco.walk", "stand", ADAPTER, "--configuration", "playground")
    assert result.returncode == 2, result.stderr
    assert "required" in result.stderr and "--lock" in result.stderr


def test_installed_evidence_command_requires_lock():
    result = _run("livingproof_sim_mujoco.evidence", ADAPTER, "playground", "out")
    assert result.returncode == 2, result.stderr
    assert "required" in result.stderr and "--lock" in result.stderr
