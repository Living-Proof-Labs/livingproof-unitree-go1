# SPDX-License-Identifier: Apache-2.0
"""A clean wheel install without livingproof-sim-mujoco still provides ``go1``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from lpl_go1 import ROOT


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, capture_output=True, text=True, **kwargs)


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build and install the wheel")
def test_clean_wheel_install_resolves_go1_without_the_simulator(tmp_path: Path):
    dist = tmp_path / "dist"
    _run(["uv", "build", "--wheel", "--out-dir", str(dist), str(ROOT)])
    (wheel,) = dist.glob("*.whl")
    env = tmp_path / "env"
    _run(["uv", "venv", "--python", "3.12", str(env)])
    python = env / "bin" / "python"
    _run(["uv", "pip", "install", "--python", str(python), "--no-deps", str(wheel)])
    _run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "livingproof-robot>=4.1.0",
            "numpy>=2.5.4",
            "onnxruntime>=1.31.1",
        ]
    )
    runtime = tmp_path / "runtime"
    expected_scenarios = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((ROOT / "verifier" / "scenarios").glob("*.json"))
    }
    prepare_env = os.environ.copy()
    prepare_env["LIVINGPROOF_GO1_DATA_ROOT"] = str(runtime)
    prepared = subprocess.run(
        [
            str(python),
            "-I",
            "-c",
            "import socket\n"
            "def _no_net(*a, **k): raise RuntimeError(f'unexpected network call: {a!r}')\n"
            "socket.create_connection = _no_net\n"
            "socket.getaddrinfo = _no_net\n"
            "socket.socket.connect = _no_net\n"
            "socket.socket.connect_ex = _no_net\n"
            "from lpl_go1.prepare import main; raise SystemExit(main())",
        ],
        capture_output=True,
        text=True,
        env=prepare_env,
        cwd=tmp_path,
    )
    assert prepared.returncode == 0, prepared.stderr
    script = textwrap.dedent(
        """
        import hashlib
        import importlib.metadata
        import json
        import math
        import os
        import sys
        from pathlib import Path

        names = {dist.metadata["Name"] for dist in importlib.metadata.distributions()}
        assert "livingproof-sim-mujoco" not in names, sorted(names)
        try:
            import livingproof_sim_mujoco
        except ImportError:
            pass
        else:
            raise SystemExit("livingproof-sim-mujoco imported")

        from livingproof_robot import load_robot, validate_scenario_configs

        scenario_configs = validate_scenario_configs("go1")
        robot = load_robot("go1")
        model = robot.model()
        path = Path(model.path)
        assert path.is_file(), path
        root = Path(os.environ["LIVINGPROOF_GO1_DATA_ROOT"])
        assert path.is_relative_to(root)
        assert ".cache/go1-model" in path.relative_to(root).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == model.sha256
        sensors = {
            "sensors": {
                "local_linvel": [0.0, 0.0, 0.0],
                "gyro": [0.0, 0.0, 0.0],
                "orientation": [1.0, 0.0, 0.0, 0.0],
            },
            "joints": {
                name: {"position": 0.0, "velocity": 0.0} for name in (
                    "FR_hip_joint", "FR_thigh_joint", "FR_calf_joint",
                    "FL_hip_joint", "FL_thigh_joint", "FL_calf_joint",
                    "RR_hip_joint", "RR_thigh_joint", "RR_calf_joint",
                    "RL_hip_joint", "RL_thigh_joint", "RL_calf_joint",
                )
            },
        }
        targets = robot.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
        assert list(targets) == list(model.actuators)
        assert len(targets) == 12
        assert all(type(value) is float and math.isfinite(value) for value in targets.values())
        assert "livingproof_sim_mujoco" not in sys.modules
        assert "mujoco" not in sys.modules
        print(
            json.dumps(
                {
                    "actuators": len(targets),
                    "sha256": model.sha256,
                    "scenarios": scenario_configs,
                }
            )
        )
        """
    )
    child_env = os.environ.copy()
    child_env.pop("MUJOCO_GL", None)
    child_env.pop("PYOPENGL_PLATFORM", None)
    child_env.pop("PYTHONPATH", None)
    child_env["LIVINGPROOF_GO1_DATA_ROOT"] = str(runtime)
    done = subprocess.run(
        [str(python), "-I", "-c", script],
        capture_output=True,
        text=True,
        env=child_env,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout.splitlines()[-1])
    assert summary["actuators"] == 12
    assert summary["scenarios"] == expected_scenarios
