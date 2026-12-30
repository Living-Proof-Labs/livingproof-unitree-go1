#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Test each original Go1 archive in a fresh environment, without rebuilding release assets.
set -euo pipefail
source=$(realpath "$1")
dist=$(realpath "$2")
version=$3
stable='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'
# Pull request builds are development versions. Release and receiver jobs never set this.
if [[ ${GO1_ALLOW_DEVELOPMENT_VERSION:-} == 1 ]]; then
  stable='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(\.dev[0-9]+)?$'
fi
if [[ ! $version =~ $stable || $version == 0.0.0 ]]; then
  echo "Expected an exact stable Go1 release version, got '$version'." >&2
  exit 1
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export MUJOCO_GL=osmesa PYOPENGL_PLATFORM=osmesa
unset PYTHONPATH
# Start from an empty data root so every installed archive proves it carries and
# materializes its pinned assets offline with no network access.
python - "$source/uv.lock" <<'PY'
from pathlib import Path
import sys
import tomllib

lock = tomllib.loads(Path(sys.argv[1]).read_bytes().decode())
for package in lock["package"]:
    if package["name"] != "livingproof-unitree-go1":
        if package["source"] != {"registry": "https://pypi.org/simple"}:
            raise SystemExit("Expected canonical PyPI dependency: " + package["name"])
PY
for filename in "livingproof_unitree_go1-$version-py3-none-any.whl" "livingproof_unitree_go1-$version.tar.gz"; do
  test -f "$dist/$filename"
  environment="$work/${filename##*.}-env"
  UV_PROJECT_ENVIRONMENT="$environment" uv --no-config --directory "$source" sync \
    --locked --no-dev --no-install-project --default-index https://pypi.org/simple
  uv --no-config pip install --no-deps --python "$environment/bin/python" "$dist/$filename"
  uv --no-config pip check --python "$environment/bin/python"
  rm -rf "$work/data"
  mkdir "$work/data"
  (
    cd "$work"
    export LIVINGPROOF_GO1_DATA_ROOT="$work/data"
    "$environment/bin/python" - "$source" "$version" <<'PY'
from importlib.metadata import PackageNotFoundError, distribution, entry_points
import json
from pathlib import Path
import sys

import lpl_go1
from lpl_go1 import BUNDLED_ASSETS, BUNDLED_DATA

source, expected = Path(sys.argv[1]), sys.argv[2]
dist = distribution("livingproof-unitree-go1")
assert dist.version == expected, dist.version
assert not any("@" in requirement.partition(";")[0] for requirement in dist.requires or ())
assert Path(lpl_go1.__file__).resolve().is_relative_to(sys.prefix)
assert lpl_go1.ROOT != source
assert BUNDLED_ASSETS.is_dir(), BUNDLED_ASSETS
# The clean install has no simulator. mujoco may remain a dev test tool.
for name in ("mujoco", "livingproof-sim", "livingproof-sim-mujoco"):
    try:
        distribution(name)
    except PackageNotFoundError:
        continue
    raise SystemExit(f"{name} is installed")
for name in ("configurations/playground.json", "manifest.json", "pins.json", "robot.json", "runner.json"):
    assert (BUNDLED_DATA / name).read_bytes() == (source / name).read_bytes(), name
expected_scenarios = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((source / "verifier" / "scenarios").glob("*.json"))
}
matches = list(entry_points(group="livingproof.robot_scenarios", name="go1"))
assert len(matches) == 1, matches
scenario_dir = matches[0].load()()
scenario_configs = {
    entry.name[:-5]: json.loads(entry.read_text(encoding="utf-8"))
    for entry in sorted(scenario_dir.iterdir(), key=lambda item: item.name)
    if entry.name.endswith(".json")
}
assert scenario_configs == expected_scenarios
import livingproof_robot
if hasattr(livingproof_robot, "validate_scenario_configs"):
    assert livingproof_robot.validate_scenario_configs("go1") == expected_scenarios
print(f"Validated {len(scenario_configs)} packaged Go1 scenario configs.")
PY
    "$environment/bin/python" - <<'PY'
import math
import socket


def _block_network(*args, **kwargs):
    raise RuntimeError(f"Unexpected network call attempted: {args!r}")


socket.create_connection = _block_network
socket.getaddrinfo = _block_network
socket.socket.connect = _block_network
socket.socket.connect_ex = _block_network

from lpl_go1.prepare import main as prepare_main

assert prepare_main() == 0

from lpl_go1.controller import joints
from lpl_go1.robot import make_robot

robot = make_robot()
model = robot.model()
sensors = {
    "sensors": {
        "local_linvel": [0.0, 0.0, 0.0],
        "gyro": [0.0, 0.0, 0.0],
        "orientation": [1.0, 0.0, 0.0, 0.0],
    },
    "joints": {name: {"position": 0.0, "velocity": 0.0} for name in joints()},
}
targets = robot.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
if list(targets) != list(model.actuators) or len(targets) != 12:
    raise SystemExit(f"expected 12 actuator targets, got {list(targets)}")
if not all(type(value) is float and math.isfinite(value) for value in targets.values()):
    raise SystemExit("actuator targets must be finite floats")
PY
  )
done
