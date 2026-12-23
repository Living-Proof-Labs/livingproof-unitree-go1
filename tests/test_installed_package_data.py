# SPDX-License-Identifier: Apache-2.0
"""Exercise an actual wheel install outside the Go1 checkout."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

from lpl_go1 import ROOT

PROFILES = (
    "configurations/playground.json",
    "manifest.json",
    "pins.json",
    "robot.json",
    "runner.json",
)


@pytest.fixture(scope="module")
def installed_site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("go1-installed")
    dist = folder / "dist"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT, check=True)
    (wheel,) = dist.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        for name in PROFILES:
            assert archive.read(f"lpl_go1/_data/{name}") == (ROOT / name).read_bytes()
        expected_scenarios = sorted((ROOT / "verifier" / "scenarios").glob("*.json"))
        assert len(expected_scenarios) == 20
        for path in expected_scenarios:
            assert archive.read(f"lpl_go1/_scenarios/{path.name}") == path.read_bytes()
        assert not any(name.startswith("lpl_go1/_data/scenarios") for name in archive.namelist())
        assert not any("/.cache/" in name for name in archive.namelist())

    site = folder / "site"
    subprocess.run(
        ["uv", "pip", "install", "--no-deps", "--target", str(site), str(wheel)], check=True
    )
    return site


def test_installed_wheel_prepares_the_original_profiles_and_runs_the_controller(
    installed_site, tmp_path
):
    site = installed_site
    outside = tmp_path / "outside"
    outside.mkdir()
    data = tmp_path / "data"
    env = {
        **os.environ,
        "PYTHONPATH": str(site),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LIVINGPROOF_GO1_DATA_ROOT": str(data),
    }

    def run(*args, check=True):
        return subprocess.run(
            [sys.executable, *args],
            cwd=outside,
            env=env,
            check=check,
            capture_output=True,
            text=True,
        )

    run(
        "-c",
        "import lpl_go1, os; from pathlib import Path; "
        "assert Path(lpl_go1.__file__).is_relative_to(os.environ['PYTHONPATH']); "
        "assert lpl_go1.ROOT == Path(os.environ['LIVINGPROOF_GO1_DATA_ROOT']); "
        "assert not lpl_go1.ROOT.exists()",
    )
    # The ordinary suite has already downloaded and verified the upstream files.
    # The installed prepare command independently re-verifies those bytes in its own root.
    for group in json.loads((ROOT / "pins.json").read_bytes())["groups"].values():
        destination = Path(group["dest"])
        # Menagerie lives under the playground dest, so the second copy meets an existing directory.
        shutil.copytree(ROOT / destination, data / destination, dirs_exist_ok=True)
    run("-m", "lpl_go1.prepare")
    for name in PROFILES:
        assert (data / name).read_bytes() == (ROOT / name).read_bytes()
    result = run(
        "-c",
        "import math; from lpl_go1.controller import joints; from lpl_go1.robot import make_robot; "
        "robot = make_robot(); model = robot.model(); "
        "assert len(model.actuators) == 12; "
        "sensors = {'sensors': {'local_linvel': [0.0, 0.0, 0.0], 'gyro': [0.0, 0.0, 0.0], "
        "'orientation': [1.0, 0.0, 0.0, 0.0]}, 'joints': {name: {'position': 0.0, 'velocity': 0.0} "
        "for name in joints()}}; "
        "targets = robot.control(sensors, {'velocity_command': [0.2, 0.0, 0.0]}); "
        "assert list(targets) == list(model.actuators); "
        "assert all(type(value) is float and math.isfinite(value) for value in targets.values())",
    )
    assert result.returncode == 0
    assert not (site / "lpl_go1" / "_data" / ".cache").exists()

    modified = data / "runner.json"
    modified.write_text("not the shipped profile")
    refused = run("-m", "lpl_go1.prepare", check=False)
    assert refused.returncode != 0
    assert "differs from the installed Go1 profile" in refused.stderr
    assert modified.read_text() == "not the shipped profile"


def test_installed_wheel_keeps_versioned_user_cache_default(installed_site, tmp_path):
    storage = tmp_path / "xdg"
    env = {
        **os.environ,
        "PYTHONPATH": str(installed_site),
        "PYTHONDONTWRITEBYTECODE": "1",
        "XDG_CACHE_HOME": str(storage),
    }
    env.pop("LIVINGPROOF_GO1_DATA_ROOT", None)
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import lpl_go1, os; from importlib.metadata import version; from pathlib import Path; "
            "assert lpl_go1.ROOT == Path(os.environ['XDG_CACHE_HOME']) / "
            "'livingproof-unitree-go1' / version('livingproof-unitree-go1'); "
            "assert not lpl_go1.ROOT.exists()",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    assert not storage.exists()


@pytest.mark.parametrize(
    "layout",
    (
        "inside-install-target",
        "inside-bundled-data",
        "inside-other-package-directory",
        "symlink-root",
        "symlink-profile-directory",
        "symlink-pin-directory",
        "symlink-pin-file",
        "non-directory-component",
    ),
)
def test_installed_prepare_rejects_unsafe_paths_before_writes_or_fetch(
    installed_site, tmp_path, layout
):
    root = tmp_path / "data"
    untouched = tmp_path / "untouched"
    untouched.mkdir()
    extra_install = tmp_path / "other-install"
    error = "Unsafe Go1 data path"
    if layout.startswith("inside-"):
        error = "Go1 data root must be outside installed package directories"
    if layout == "inside-install-target":
        root = installed_site / "runtime-test"
    elif layout == "inside-bundled-data":
        root = installed_site / "lpl_go1" / "_data" / "runtime-test"
    elif layout == "inside-other-package-directory":
        extra_install.mkdir()
        root = extra_install / "runtime-test"
    elif layout == "symlink-root":
        root.symlink_to(untouched, target_is_directory=True)
    elif layout == "symlink-profile-directory":
        root.mkdir()
        (root / "configurations").symlink_to(untouched, target_is_directory=True)
    elif layout == "non-directory-component":
        root.mkdir()
        (root / "configurations").write_text("fixture")
    else:
        group = next(iter(json.loads((ROOT / "pins.json").read_bytes())["groups"].values()))
        pin_root = root / group["dest"]
        if layout == "symlink-pin-directory":
            pin_root.parent.mkdir(parents=True)
            pin_root.symlink_to(untouched, target_is_directory=True)
        else:
            leaf = pin_root / next(iter(group["files"]))
            leaf.parent.mkdir(parents=True)
            leaf.symlink_to(untouched / "fixture")

    env = {
        **os.environ,
        "PYTHONPATH": str(installed_site),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LIVINGPROOF_GO1_DATA_ROOT": str(root),
        "GO1_TEST_OTHER_INSTALL": str(extra_install),
    }
    refused = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, site; from lpl_go1 import prepare; "
            "site.getsitepackages = lambda: [os.environ['GO1_TEST_OTHER_INSTALL']]\n"
            "def no_fetch(root): raise AssertionError('unexpected asset fetch')\n"
            "prepare.pins.fetch = no_fetch\n"
            "raise SystemExit(prepare.main())",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert refused.returncode == 2, refused.stderr
    assert error in refused.stderr
    assert not (root / "robot.json").exists()
    assert not (root / "pins.json").exists()
    assert not list(untouched.iterdir())
