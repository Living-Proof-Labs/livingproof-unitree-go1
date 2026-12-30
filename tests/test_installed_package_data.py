# SPDX-License-Identifier: Apache-2.0
"""Exercise an actual wheel install outside the Go1 checkout, completely offline."""

import hashlib
import json
import os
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

BLOCK_NETWORK = (
    "import socket\n"
    "def _no_net(*a, **k): raise RuntimeError(f'unexpected network call: {a!r}')\n"
    "socket.create_connection = _no_net\n"
    "socket.getaddrinfo = _no_net\n"
    "socket.socket.connect = _no_net\n"
    "socket.socket.connect_ex = _no_net\n"
)


@pytest.fixture(scope="module")
def installed_site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("go1-installed")
    dist = folder / "dist"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT, check=True)
    (wheel,) = dist.glob("*.whl")
    pins = json.loads((ROOT / "pins.json").read_bytes())["groups"]
    with zipfile.ZipFile(wheel) as archive:
        for name in PROFILES:
            assert archive.read(f"lpl_go1/_data/{name}") == (ROOT / name).read_bytes()
        expected_scenarios = sorted((ROOT / "verifier" / "scenarios").glob("*.json"))
        assert len(expected_scenarios) == 20
        for path in expected_scenarios:
            assert archive.read(f"lpl_go1/_scenarios/{path.name}") == path.read_bytes()
        expected_assets = set()
        for group_name, group in pins.items():
            for rel_path, entry in group["files"].items():
                arcname = f"lpl_go1/_assets/{group_name}/{rel_path}"
                expected_assets.add(arcname)
                payload = archive.read(arcname)
                assert len(payload) == entry["bytes"], f"{group_name}:{rel_path}"
                assert hashlib.sha256(payload).hexdigest() == entry["sha256"], (
                    f"{group_name}:{rel_path}"
                )
        actual_assets = {name for name in archive.namelist() if name.startswith("lpl_go1/_assets/")}
        assert actual_assets == expected_assets
        assert not any(name.startswith("lpl_go1/_data/scenarios") for name in archive.namelist())
        assert not any("/.cache/" in name for name in archive.namelist())

    site = folder / "site"
    subprocess.run(
        ["uv", "pip", "install", "--no-deps", "--target", str(site), str(wheel)], check=True
    )
    return site


def test_installed_wheel_prepares_offline_and_runs_the_controller(installed_site, tmp_path):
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
    # Start from a completely empty data root with network calls blocked:
    # the wheel must materialize every profile and pinned asset offline.
    prepared = run(
        "-c",
        BLOCK_NETWORK + "from lpl_go1.prepare import main; raise SystemExit(main())",
    )
    assert prepared.returncode == 0
    for name in PROFILES:
        assert (data / name).read_bytes() == (ROOT / name).read_bytes()
    for group in json.loads((ROOT / "pins.json").read_bytes())["groups"].values():
        for rel_path, entry in group["files"].items():
            dest = data / group["dest"] / rel_path
            assert dest.is_file(), dest
            assert dest.stat().st_size == entry["bytes"]
            assert hashlib.sha256(dest.read_bytes()).hexdigest() == entry["sha256"]
    result = run(
        "-c",
        BLOCK_NETWORK
        + "import math; from lpl_go1.controller import joints; from lpl_go1.robot import make_robot; "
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
    modified.write_text("not the shipped profile", encoding="utf-8")
    refused = run("-m", "lpl_go1.prepare", check=False)
    assert refused.returncode != 0
    assert "differs from the installed Go1 profile" in refused.stderr
    assert modified.read_text(encoding="utf-8") == "not the shipped profile"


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
def test_installed_prepare_rejects_unsafe_paths_before_writes_or_copy(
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
        (root / "configurations").write_text("fixture", encoding="utf-8")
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
            "def no_materialize(*a, **k): raise AssertionError('unexpected asset copy')\n"
            "prepare.pins.materialize = no_materialize\n"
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
