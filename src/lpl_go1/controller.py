# SPDX-License-Identifier: Apache-2.0
"""The Playground Go1 controller from plain numbers: no simulator, no ``mujoco``, no ``torch``.

The pinned ``go1_policy.onnx`` (``pins.json``) runs through :class:`lpl_go1.policy.PolicyRunner`,
configured from ``configurations/playground.json``. The observation order is local linear
velocity, gyro, gravity, joint position minus the home pose, joint velocity, last action,
then the command. There is no gait phase. Gravity comes from the ``orientation`` sensor,
a ``framequat`` of the ``imu`` site. Joint and actuator names are read from the pinned
MJCF in actuator order. The robot acts on every control call (the simulator owns the
physics step). The profile's ``first_tick`` 4 and the 0.004 s physics step describe
Playground's own loop, not this one.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from lpl_go1 import ROOT
from lpl_go1.pins import load_pins, local, sha256
from lpl_go1.policy import ObsTerm, PolicyRunner, PolicySpec
from lpl_go1.steering import RANGE_SENSOR_BODY, RANGE_SENSOR_SITES, RANGE_SENSORS, RANGE_SITE_POS

CONFIGURATION = "playground"
POLICY = "mujoco_playground/experimental/sim2sim/onnx/go1_policy.onnx"
MODEL = "mujoco_playground/_src/locomotion/go1/xmls/go1_mjx_feetonly.xml"
SCENE = "mujoco_playground/_src/locomotion/go1/xmls/scene_mjx_feetonly_flat_terrain.xml"
# Written under the runtime root. The pinned robot file stays unchanged.
MODEL_DESCRIPTION_DIR = Path(".cache") / "go1-model"
PIN_GROUP = "playground"
BASE_BODY = "trunk"
KEYFRAME = "home"
ACTUATOR_COUNT = 12

# Model sensors the controller reads (names in go1_mjx_feetonly.xml).
LINVEL_SENSOR = "local_linvel"
GYRO_SENSOR = "gyro"
ORIENTATION_SENSOR = "orientation"
IMU_SENSORS = (LINVEL_SENSOR, GYRO_SENSOR, ORIENTATION_SENSOR)
SENSORS = (*IMU_SENSORS, *RANGE_SENSORS)

# Free-joint pose (x, y, z, quaternion w x y z) of the Playground ``home`` keyframe.
# The keyframe is defined in scene_mjx_feetonly_flat_terrain.xml. The robot MJCF it
# includes has none, so the model description adds this pose in front of the joint angles.
HOME_FREE = (0.0, 0.0, 0.278, 1.0, 0.0, 0.0, 0.0)

# qpos[7:] and ctrl of that keyframe, in actuator order.
HOME_POSE = (
    0.1, 0.9, -1.8,
    -0.1, 0.9, -1.8,
    0.1, 0.9, -1.8,
    -0.1, 0.9, -1.8,
)  # fmt: skip

OBSERVATION_ORDER = (
    "local_linvel",
    "gyro",
    "gravity",
    "joint_pos",
    "joint_vel",
    "last_action",
    "command",
)


def configuration(root: Path = ROOT) -> dict:
    """The Playground configuration profile, read as data."""
    return json.loads((Path(root) / "configurations" / f"{CONFIGURATION}.json").read_text())


def pinned(path: str, root: Path = ROOT) -> tuple[Path, str]:
    """The local path of a pinned Playground file and the sha256 ``pins.json`` records."""
    group = load_pins(root)["groups"][PIN_GROUP]
    return local(PIN_GROUP, path, root), group["files"][path]["sha256"]


def _actuator_pairs(root: Path = ROOT) -> tuple[tuple[str, str], ...]:
    """``(actuator name, joint name)`` in the pinned MJCF's actuator order."""
    robot_xml, _digest = pinned(MODEL, root)
    if not robot_xml.is_file():
        raise FileNotFoundError(
            f"{robot_xml} is missing. Prepare the Go1 runtime with `python -m lpl_go1.prepare`."
        )
    actuator = ET.parse(robot_xml).getroot().find("actuator")
    if actuator is None:
        raise ValueError(f"{robot_xml} has no actuator block")
    pairs = []
    for element in actuator:
        name, joint = element.get("name"), element.get("joint")
        if not name or not joint:
            raise ValueError(f"{robot_xml} has an actuator without a name and a joint")
        pairs.append((name, joint))
    if len(pairs) != ACTUATOR_COUNT:
        raise ValueError(f"{robot_xml} has {len(pairs)} actuators, expected {ACTUATOR_COUNT}")
    return tuple(pairs)


def joints(root: Path = ROOT) -> tuple[str, ...]:
    """Joint names in actuator order."""
    return tuple(joint for _name, joint in _actuator_pairs(root))


def actuators(root: Path = ROOT) -> tuple[str, ...]:
    """Actuator names in the pinned MJCF's actuator order."""
    return tuple(name for name, _joint in _actuator_pairs(root))


def spec(root: Path = ROOT) -> PolicySpec:
    conf = configuration(root)
    settings = conf["settings"]
    order = settings["observation"]["order"]
    if tuple(order) != OBSERVATION_ORDER:
        raise ValueError(f"unsupported observation order {order}")
    joint_names = list(joints(root))
    actuator_names = list(actuators(root))
    if len(HOME_POSE) != len(joint_names):
        raise ValueError("the home pose does not match the MJCF actuators")
    limits = settings["limits"]["target_range_rad"]
    missing = [name for name in joint_names if name not in limits]
    if missing:
        raise ValueError(f"target_range_rad has no clamp for {missing}")
    return PolicySpec(
        joints=joint_names,
        actuators=actuator_names,
        default_pose=list(HOME_POSE),
        action_scale=settings["action_scale"],
        decimation=1,
        first_tick=0,
        obs=[
            ObsTerm("sensor", LINVEL_SENSOR),
            ObsTerm("sensor", GYRO_SENSOR),
            ObsTerm("gravity", ORIENTATION_SENSOR),
            ObsTerm("joint_pos"),
            ObsTerm("joint_vel"),
            ObsTerm("last_action"),
            ObsTerm("command"),
        ],
        actuation="position",
        target_range=[tuple(limits[name]) for name in joint_names],
    )


def control_dt_s(root: Path = ROOT) -> float:
    return float(configuration(root)["settings"]["ctrl_dt_s"])


def _numbers(values) -> str:
    return " ".join(format(float(value), ".12g") for value in values)


def _described_xml_from_pinned(robot_xml: Path, qpos: str, ctrl: str) -> str:
    """Build the self-contained MJCF adding rangefinder sites/sensors and the keyframe."""
    tree = ET.parse(robot_xml)
    xml_root = tree.getroot()
    xml_dir = robot_xml.parent.resolve()
    for element in xml_root.iter():
        file_attr = element.attrib.get("file")
        if file_attr and not Path(file_attr).is_absolute():
            element.attrib["file"] = (xml_dir / file_attr).resolve().as_posix()

    sensor_body = xml_root.find(f".//body[@name={RANGE_SENSOR_BODY!r}]")
    if sensor_body is None:
        raise ValueError(f"pinned model {robot_xml} has no body named {RANGE_SENSOR_BODY!r}")
    for name, zaxis in RANGE_SENSOR_SITES:
        ET.SubElement(
            sensor_body,
            "site",
            name=name,
            pos=RANGE_SITE_POS,
            zaxis=zaxis,
            size="0.01",
        )

    sensor_block = xml_root.find("sensor")
    if sensor_block is None:
        sensor_block = ET.SubElement(xml_root, "sensor")
    for name, _ in RANGE_SENSOR_SITES:
        ET.SubElement(sensor_block, "rangefinder", name=name, site=name)

    keyframe_block = ET.SubElement(xml_root, "keyframe")
    ET.SubElement(keyframe_block, "key", name=KEYFRAME, qpos=qpos, ctrl=ctrl)

    serialized = ET.tostring(xml_root, encoding="unicode")
    return f"<!-- source: {robot_xml.resolve().as_posix()} -->\n{serialized}\n"


def described_model(root: Path = ROOT) -> tuple[Path, str]:
    """The MJCF a simulator loads: the pinned robot file plus the ``home`` keyframe.

    The pinned ``go1_mjx_feetonly.xml`` has no keyframes. Playground defines ``home``
    on the scene that includes that file, and that scene also adds a floor. This
    description includes the pinned robot file and adds the keyframe. It does not
    include the scene. A simulator that loads the returned path finds the keyframe
    the model names. The description is written under the runtime root. The pinned
    robot file is not copied.
    """
    robot_xml, _digest = pinned(MODEL, root)
    qpos = _numbers((*HOME_FREE, *HOME_POSE))
    ctrl = _numbers(HOME_POSE)
    if robot_xml.is_file():
        body = _described_xml_from_pinned(robot_xml, qpos, ctrl)
    else:
        body = (
            '<mujoco model="go1">\n'
            f"  <include file={quoteattr(robot_xml.resolve().as_posix())}/>\n"
            "  <keyframe>\n"
            f"    <key name={quoteattr(KEYFRAME)} qpos={quoteattr(qpos)} ctrl={quoteattr(ctrl)}/>\n"
            "  </keyframe>\n"
            "</mujoco>\n"
        )
    raw = body.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path(root) / MODEL_DESCRIPTION_DIR
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{digest}.xml"
    if not dest.is_file() or sha256(dest) != digest:
        temporary = dest.with_suffix(".xml.tmp")
        temporary.write_bytes(raw)
        temporary.replace(dest)
    return dest, digest


def runner(root: Path = ROOT) -> PolicyRunner:
    """A fresh runner for the pinned policy; refuses a missing or altered policy file."""
    path, digest = pinned(POLICY, root)
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} is missing. Prepare the Go1 runtime with "
            "`python -m lpl_go1.prepare` and set LIVINGPROOF_GO1_DATA_ROOT when the "
            "runtime is not the checkout."
        )
    if sha256(path) != digest:
        raise RuntimeError(f"{path} does not match its pins.json sha256")
    return PolicyRunner(path, spec(root), control_dt_s(root))
