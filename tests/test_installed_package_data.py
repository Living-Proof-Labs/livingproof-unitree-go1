# SPDX-License-Identifier: Apache-2.0
"""Exercise an actual wheel install outside the Go1 checkout."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from lpl_go1 import ROOT

PROFILES = (
    "configurations/playground.json",
    "manifest.json",
    "pins.json",
    "robot.json",
    "runner.json",
)


def test_installed_wheel_prepares_the_original_profiles_and_runs_the_controller(tmp_path):
    dist = tmp_path / "dist"
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT, check=True)
    (wheel,) = dist.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        for name in PROFILES:
            assert archive.read(f"lpl_go1/_data/{name}") == (ROOT / name).read_bytes()
        assert not any("/.cache/" in name for name in archive.namelist())

    site = tmp_path / "site"
    subprocess.run(
        ["uv", "pip", "install", "--no-deps", "--target", str(site), str(wheel)], check=True
    )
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
        shutil.copytree(ROOT / destination, data / destination)
    run("-m", "lpl_go1.prepare")
    for name in PROFILES:
        assert (data / name).read_bytes() == (ROOT / name).read_bytes()
    result = run(
        "-c",
        "from lpl_go1.adapter import ROBOT; from lpl_go1.playground_reference import compare; "
        "assert ROBOT.robot()['id'] == 'unitree-go1'; "
        "assert ROBOT.configuration('playground')['name'] == 'playground'; "
        "assert ROBOT.runner_settings(); "
        "assert compare(ticks=10)['bit_exact']",
    )
    assert result.returncode == 0
    assert not (site / "lpl_go1" / "_data" / ".cache").exists()

    modified = data / "runner.json"
    modified.write_text("not the shipped profile")
    refused = run("-m", "lpl_go1.prepare", check=False)
    assert refused.returncode != 0
    assert "differs from the installed Go1 profile" in refused.stderr
    assert modified.read_text() == "not the shipped profile"
