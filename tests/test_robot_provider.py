# SPDX-License-Identifier: Apache-2.0
"""The ``go1`` provider for ``livingproof.robots``: model(), control(), no simulator."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
import textwrap
import tomllib
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest
from livingproof_robot import (
    ControllableRobot,
    Robot,
    RobotModel,
    available_robots,
    load_robot,
)

from lpl_go1 import ROOT, controller
from lpl_go1.pins import sha256
from lpl_go1.robot import Go1Robot, make_robot
from livingproof_robot import (
    RobotSchemaError,
    validate_command,
    validate_model,
    validate_observation_values,
    validate_targets,
)

# Radians. The policy runs in float32 and gravity is rebuilt from a quaternion.
ATOL = 1e-5
FORBIDDEN = ("mujoco", "torch", "livingproof_sim", "livingproof_sim_mujoco")
TRACE = ROOT / "tests/data/playground-reference-100.npz"
MENAGERIE_DEST = Path(".cache/playground/mujoco_playground/mujoco_menagerie")


def _limits():
    table = controller.configuration()["settings"]["limits"]["target_range_rad"]
    return np.array([table[name] for name in controller.joints()])


def _expected_targets(prediction):
    """What the Playground loop writes into data.ctrl, clamped to the profile ranges."""
    raw = np.asarray(controller.HOME_POSE) + 0.5 * np.asarray(prediction, dtype=np.float64)
    return np.clip(raw, _limits()[:, 0], _limits()[:, 1])


def _targets_array(targets):
    assert list(targets) == list(controller.actuators())
    return np.array([targets[name] for name in controller.actuators()])


def _quaternion_with_gravity(gravity):
    """A w x y z quaternion whose frame sees world -z as ``gravity``."""
    down, g = np.array([0.0, 0.0, -1.0]), np.asarray(gravity, dtype=np.float64)
    g = g / np.linalg.norm(g)
    quat = np.array([1.0 + down @ g, *np.cross(down, g)])
    quat /= np.linalg.norm(quat)
    return np.array([quat[0], -quat[1], -quat[2], -quat[3]])


def _sensors_from_row(row):
    """Rebuild one step observation from a reference-trace row.

    The trace stores gravity, not the IMU quaternion, and joint positions relative to home.
    """
    default = np.asarray(controller.HOME_POSE)
    return {
        "sensors": {
            "local_linvel": row[0:3].tolist(),
            "gyro": row[3:6].tolist(),
            "orientation": _quaternion_with_gravity(row[6:9]).tolist(),
        },
        "joints": {
            name: {"position": float(position), "velocity": float(velocity)}
            for name, position, velocity in zip(
                controller.joints(), row[9:21] + default, row[21:33]
            )
        },
    }


def _home_keyframe(path: Path) -> tuple[np.ndarray, np.ndarray]:
    key = ET.parse(path).getroot().find("keyframe")
    element = next(item for item in key if item.get("name") == controller.KEYFRAME)
    return (
        np.array([float(part) for part in element.get("qpos").split()]),
        np.array([float(part) for part in element.get("ctrl").split()]),
    )


def _attach(described_path: str) -> mujoco.MjModel:
    child = mujoco.MjSpec.from_file(described_path)
    world = mujoco.MjSpec.from_string(
        '<mujoco><worldbody><geom name="floor" type="plane" size="0 0 1"/></worldbody></mujoco>'
    )
    frame = world.worldbody.add_frame(pos=[0.0, 0.0, 0.0], quat=[1.0, 0.0, 0.0, 0.0])
    world.attach(child, frame=frame, prefix="")
    return world.compile()


# --- the provider resolves by name --------------------------------------------------------


def test_load_robot_go1_is_a_robot_and_a_controllable_robot():
    assert "go1" in available_robots()
    robot = load_robot("go1")
    assert isinstance(robot, Robot) and isinstance(robot, ControllableRobot)
    assert isinstance(robot, Go1Robot)


def test_the_entry_point_is_declared_in_the_package_metadata():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["entry-points"]["livingproof.robots"] == {"go1": "lpl_go1.robot:make_robot"}


def test_make_robot_takes_no_arguments_and_returns_a_fresh_robot():
    first, second = make_robot(), make_robot()
    assert first is not second
    with pytest.raises(TypeError):
        make_robot("go1")


def test_prepare_uses_offline_bundled_assets():
    source = (ROOT / "src/lpl_go1/prepare.py").read_text()
    assert "livingproof_sim_mujoco" not in source
    assert "pins.fetch" not in source
    assert "urllib" not in source
    assert "pins.materialize" in source
    assert "pins.verify" in source


# --- the model description matches the pinned files ---------------------------------------


def test_model_sha256_is_the_digest_of_the_file_the_simulator_loads():
    """The loaded file includes the pinned robot MJCF, sits under the runtime root, and hashes."""
    model = Go1Robot().model()
    assert isinstance(model, RobotModel)
    path = Path(model.path)
    assert path.is_file()
    assert path.is_relative_to(ROOT)
    assert controller.MODEL_DESCRIPTION_DIR in path.relative_to(ROOT).parents
    assert sha256(path) == model.sha256
    robot_xml, pinned = controller.pinned(controller.MODEL)
    assert robot_xml.name == "go1_mjx_feetonly.xml"
    assert sha256(robot_xml) == pinned
    text = path.read_text(encoding="utf-8")
    assert robot_xml.resolve().as_posix() in text
    assert f'name="{controller.KEYFRAME}"' in text
    scene_xml, _scene_digest = controller.pinned(controller.SCENE)
    assert scene_xml.name not in text


def test_model_fields_describe_the_playground_go1():
    model = Go1Robot().model()
    assert (model.format, model.base_body, model.keyframe) == ("mjcf", "trunk", "home")
    assert model.control_dt_s == 0.02
    assert model.sensors == (
        "local_linvel",
        "gyro",
        "orientation",
        "range_front",
        "range_front_left",
        "range_front_right",
        "range_left",
        "range_right",
    )
    assert model.actuators == controller.actuators()
    assert len(model.actuators) == 12 == len(set(model.actuators))
    assert model.to_config()["actuators"] == list(model.actuators)


def test_model_names_exist_in_the_model_the_simulator_loads():
    described = Go1Robot().model()
    compiled = _attach(described.path)
    for name in described.actuators:
        assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_ACTUATOR, name) >= 0
    for name in described.sensors:
        assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_SENSOR, name) >= 0
    orientation = compiled.sensor("orientation")
    assert int(orientation.type[0]) == int(mujoco.mjtSensor.mjSENS_FRAMEQUAT)
    assert compiled.site(int(orientation.objid[0])).name == "imu"
    assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_BODY, described.base_body) >= 0


def test_the_home_keyframe_matches_the_pinned_scene():
    """qpos (19) and ctrl (12) are the scene's ``home`` key, not another key in that file."""
    described = Go1Robot().model()
    described_qpos, described_ctrl = _home_keyframe(Path(described.path))
    scene_path, _digest = controller.pinned(controller.SCENE)
    scene_qpos, scene_ctrl = _home_keyframe(scene_path)
    assert described_qpos.shape == (19,) and described_ctrl.shape == (12,)
    assert np.array_equal(described_qpos, scene_qpos)
    assert np.array_equal(described_ctrl, scene_ctrl)
    assert np.array_equal(described_qpos[7:], controller.HOME_POSE)
    assert np.array_equal(described_qpos[:7], controller.HOME_FREE)
    compiled_scene = mujoco.MjModel.from_xml_path(str(scene_path))
    key = compiled_scene.key(controller.KEYFRAME).id
    assert np.allclose(compiled_scene.key_qpos[key], scene_qpos)
    assert np.allclose(compiled_scene.key_ctrl[key], scene_ctrl)


def test_the_model_description_compiles_standalone_and_attached():
    """A path load resolves the MJCF's own mesh filenames.

    Moving the menagerie group back to ``.cache/menagerie`` leaves those filenames
    pointing at files the fetch no longer writes, and both compiles fail.
    """
    pins = json.loads((ROOT / "pins.json").read_text())
    dest = Path(pins["groups"]["menagerie"]["dest"])
    assert dest == MENAGERIE_DEST
    robot_xml, _digest = controller.pinned(controller.MODEL)
    mesh = next(
        element.get("file")
        for element in ET.parse(robot_xml).getroot().find("asset")
        if element.tag == "mesh"
    )
    resolved = (robot_xml.parent / mesh).resolve()
    assert resolved.is_file()
    assert resolved.is_relative_to((ROOT / dest).resolve())
    described = Go1Robot().model()
    standalone = mujoco.MjSpec.from_file(described.path).compile()
    assert standalone.nu == 12
    compiled = _attach(described.path)
    key_id = mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_KEY, described.keyframe)
    assert key_id >= 0
    assert mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_BODY, "probe") < 0
    scene_path, _scene_digest = controller.pinned(controller.SCENE)
    scene = mujoco.MjModel.from_xml_path(str(scene_path))
    scene_key = scene.key(described.keyframe).id
    assert np.allclose(compiled.key_qpos[key_id], scene.key_qpos[scene_key])
    assert np.allclose(compiled.key_ctrl[key_id], scene.key_ctrl[scene_key])


def test_the_policy_spec_uses_the_go1_observation_and_acts_every_call():
    built = controller.spec()
    assert tuple(built.joints) == controller.joints()
    assert tuple(built.actuators) == controller.actuators()
    assert [tuple(bound) for bound in built.target_range] == [tuple(bound) for bound in _limits()]
    assert built.action_scale == 0.5
    assert built.decimation == 1 and built.first_tick == 0
    assert [term.kind for term in built.obs] == [
        "sensor",
        "sensor",
        "gravity",
        "joint_pos",
        "joint_vel",
        "last_action",
        "command",
    ]
    assert [term.source for term in built.obs[:3]] == [
        controller.LINVEL_SENSOR,
        controller.GYRO_SENSOR,
        controller.ORIENTATION_SENSOR,
    ]
    assert "phase" not in {term.kind for term in built.obs}
    assert controller.control_dt_s() == 0.02


# --- control equals the committed reference trace -----------------------------------------


def test_control_equals_the_committed_reference_trace_over_100_ticks():
    """tests/data/playground-reference-100.npz is the Playground loop's own log.

    Rebuild the step observation from each row. Tolerance is ATOL radians: the policy is
    float32, and gravity is a quaternion rebuilt from the recorded vector.
    """
    trace = np.load(TRACE)
    assert trace["obs"].shape == (100, 48)
    assert trace["actions"].shape[0] == 100
    robot = Go1Robot()
    worst = 0.0
    for row, action in zip(trace["obs"], trace["actions"]):
        sensors = _sensors_from_row(row)
        got = _targets_array(robot.control(sensors, {"velocity_command": row[45:48].tolist()}))
        worst = max(worst, float(np.abs(got - _expected_targets(action)).max()))
    assert worst <= ATOL


# --- the command reaches the policy -------------------------------------------------------


@pytest.fixture(scope="module")
def sensors():
    trace = np.load(TRACE)
    return _sensors_from_row(trace["obs"][0])


def test_zero_and_forward_commands_give_different_targets_on_the_same_sensors(sensors):
    still = _targets_array(Go1Robot().control(sensors, {"velocity_command": [0.0, 0.0, 0.0]}))
    forward = _targets_array(Go1Robot().control(sensors, {"velocity_command": [0.5, 0.0, 0.0]}))
    assert np.abs(still - forward).max() > 1e-3


def test_a_missing_command_means_zero(sensors):
    explicit = Go1Robot().control(sensors, {"velocity_command": [0.0, 0.0, 0.0]})
    assert Go1Robot().control(sensors, {}) == explicit
    assert Go1Robot().control(sensors, None) == explicit


@pytest.mark.parametrize(
    "bad", [[0.5], [0.5, 0.0, 0.0, 0.0], "fast", [0.5, float("nan"), 0.0], 3.0]
)
def test_a_malformed_velocity_command_is_refused(sensors, bad):
    with pytest.raises(Exception, match="velocity_command"):
        Go1Robot().control(sensors, {"velocity_command": bad})


# --- no simulation, physics or torch import -----------------------------------------------


def test_importing_the_robot_in_a_fresh_interpreter_loads_no_simulator_or_torch(sensors):
    code = textwrap.dedent(
        f"""
        import json, sys
        import lpl_go1.robot
        robot = lpl_go1.robot.make_robot()
        robot.model()
        robot.control(json.loads(sys.argv[1]), {{"velocity_command": [0.5, 0.0, 0.0]}})
        loaded = sorted(
            m for m in sys.modules
            if m.split(".")[0] in {FORBIDDEN!r}
        )
        print(json.dumps(loaded))
        """
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, json.dumps(sensors)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == []


def test_mujoco_is_installed_and_the_simulator_package_is_not():
    """The fresh-interpreter check is meaningful for mujoco, which the tests compile with.

    ``livingproof_sim_mujoco`` is not installed. A provider import of it fails the
    fresh-interpreter check, and this check fails if the suite starts depending on it.
    """
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import importlib.util; "
            "assert importlib.util.find_spec('mujoco') is not None; "
            "assert importlib.util.find_spec('livingproof_sim_mujoco') is None",
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


# --- the robot contract around model() and control() -------------------------------------


def test_capabilities_apply_and_observe():
    robot = Go1Robot()
    assert [(item.name, item.version) for item in robot.capabilities()] == [("locomotion", "1.0")]
    assert robot.apply({"velocity_command": [0.0, 0.0, 0.0]}) is None
    first = robot.observe()
    assert first.time_s == 0.0 and first.values == {"actuator_targets": {}, "tick": 0}


def test_observe_returns_the_last_targets_and_tick(sensors):
    robot = Go1Robot()
    targets = robot.control(sensors, {})
    robot.control(sensors, {})
    seen = robot.observe()
    assert seen.values["tick"] == 2 and seen.time_s == pytest.approx(0.04)
    assert set(seen.values["actuator_targets"]) == set(targets)
    assert seen.values["actuator_targets"] != targets


def test_targets_are_keyed_by_actuator_name_and_clamped(sensors):
    targets = Go1Robot().control(sensors, {"velocity_command": [1.0, 0.0, 0.0]})
    assert list(targets) == list(Go1Robot().model().actuators)
    values = np.array(list(targets.values()))
    assert np.all(values >= _limits()[:, 0]) and np.all(values <= _limits()[:, 1])
    assert all(type(value) is float for value in targets.values())


# --- dependency floors (floors, never exact versions) -------------------------------------


def _requirement(prefix):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    (found,) = [item for item in project["dependencies"] if item.startswith(prefix)]
    return found


def test_onnxruntime_is_a_direct_floor_not_an_exact_pin():
    requirement = _requirement("onnxruntime")
    assert ">=" in requirement and "==" not in requirement


@pytest.mark.parametrize("module", ["pins", "policy"])
def test_recovered_modules_name_their_source_commit(module):
    source = (ROOT / f"src/lpl_go1/{module}.py").read_text()
    assert "livingproof-sim-mujoco@124a0306e3acf1a30be2ac17a624f43eb6c931b3" in source


# --- the livingproof-robot schemas (livingproof-robot#25) ---------------------------------


def test_an_unknown_command_key_is_refused_before_the_policy_runs(tmp_path):
    robot = Go1Robot(root=tmp_path)  # no runtime here: loading the policy would fail
    with pytest.raises(RobotSchemaError, match="'gait' was unexpected"):
        robot.control({}, {"gait": "walk"})


def test_an_unknown_apply_key_is_refused():
    with pytest.raises(RobotSchemaError, match="'anything' was unexpected"):
        Go1Robot().apply({"anything": 1})


def test_real_control_io_passes_the_schemas(sensors):
    robot = Go1Robot()
    command = {"velocity_command": [0.5, 0.0, 0.0]}
    validate_command(command)
    targets = robot.control(sensors, command)
    validate_targets(targets, robot.model())
    validate_observation_values(robot.observe())
    validate_model(robot.model())


def test_a_target_for_an_unknown_actuator_is_refused(sensors, monkeypatch):
    robot = Go1Robot()
    robot.control(sensors, {})  # loads the policy runner
    monkeypatch.setattr(robot._runner, "act", lambda sensors, velocity: {"not_an_actuator": 0.0})
    with pytest.raises(RobotSchemaError, match="'not_an_actuator' not among the model's actuators"):
        robot.control(sensors, {})


def test_a_model_the_schema_rejects_is_refused(monkeypatch):
    monkeypatch.setattr(controller, "BASE_BODY", "")
    with pytest.raises(RobotSchemaError, match=r"robot_model\['base_body'\]"):
        Go1Robot().model()


def test_an_observation_the_schema_rejects_is_refused():
    robot = Go1Robot()
    robot._targets = {"x": float("nan")}
    with pytest.raises(RobotSchemaError, match=r"observation_values\['actuator_targets'\]\['x'\]"):
        robot.observe()
