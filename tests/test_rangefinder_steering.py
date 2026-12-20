# SPDX-License-Identifier: Apache-2.0
"""Functional tests for trunk-mounted rangefinder sensors and reactive steering."""

from __future__ import annotations

import mujoco
import numpy as np
import pytest

from lpl_go1 import ROOT, controller
from lpl_go1.robot import Go1Robot
from lpl_go1.steering import RANGE_SENSORS, RangefinderSteerer


def _obs_with_ranges(ranges: dict[str, float] | None = None) -> dict:
    trace = np.load(ROOT / "tests/data/playground-reference-100.npz")
    row = trace["obs"][0]
    default = np.asarray(controller.HOME_POSE)
    sensor_values: dict[str, list[float]] = {
        "local_linvel": row[0:3].tolist(),
        "gyro": row[3:6].tolist(),
        "orientation": [1.0, 0.0, 0.0, 0.0],
    }
    if ranges is not None:
        for key, value in ranges.items():
            sensor_values[key] = [float(value)]
    return {
        "sensors": sensor_values,
        "joints": {
            name: {"position": float(position), "velocity": float(velocity)}
            for name, position, velocity in zip(
                controller.joints(), row[9:21] + default, row[21:33]
            )
        },
    }


def test_described_model_rangefinders_measure_surrounding_walls_without_self_occlusion():
    """Attached into a box enclosure, all five rangefinders report unobstructed wall distances."""
    described = Go1Robot().model()
    child = mujoco.MjSpec.from_file(described.path)
    world = mujoco.MjSpec.from_string(
        """
        <mujoco>
          <worldbody>
            <geom name="floor" type="plane" size="5 5 0.1"/>
            <geom name="wall_front" type="box" pos="2.05 0 0.5" size="0.05 3.0 0.5"/>
            <geom name="wall_left"  type="box" pos="0 1.05 0.5" size="3.0 0.05 0.5"/>
            <geom name="wall_right" type="box" pos="0 -1.55 0.5" size="3.0 0.05 0.5"/>
          </worldbody>
        </mujoco>
        """
    )
    frame = world.worldbody.add_frame(pos=[0.0, 0.0, 0.0], quat=[1.0, 0.0, 0.0, 0.0])
    world.attach(child, frame=frame, prefix="")
    compiled = world.compile()
    data = mujoco.MjData(compiled)
    key_id = mujoco.mj_name2id(compiled, mujoco.mjtObj.mjOBJ_KEY, described.keyframe)
    mujoco.mj_resetDataKeyframe(compiled, data, key_id)
    mujoco.mj_forward(compiled, data)

    readings = {}
    for name in RANGE_SENSORS:
        sensor = compiled.sensor(name)
        assert int(sensor.type[0]) == int(mujoco.mjtSensor.mjSENS_RANGEFINDER)
        readings[name] = float(data.sensordata[int(sensor.adr[0])])

    assert readings["range_front"] == pytest.approx(2.0, abs=0.05)
    assert readings["range_left"] == pytest.approx(1.0, abs=0.05)
    assert readings["range_right"] == pytest.approx(1.5, abs=0.05)
    assert readings["range_front_left"] > readings["range_left"]
    assert readings["range_front_right"] > readings["range_right"]


def test_steerer_passes_through_without_ranges_or_in_open_space():
    steerer = RangefinderSteerer()
    cmd = [0.5, 0.0, 0.0]
    assert steerer.steer({"sensors": {}}, cmd) == cmd
    open_space = {"sensors": {name: [-1.0] for name in RANGE_SENSORS}}
    assert steerer.steer(open_space, cmd) == cmd
    assert steerer.steer(open_space, [0.0, 0.0, 0.0]) == [0.0, 0.0, 0.0]
    assert steerer.steer(open_space, [-0.3, 0.0, 0.0]) == [-0.3, 0.0, 0.0]
    explicit_turn = {"sensors": {name: [0.8] for name in RANGE_SENSORS}}
    assert steerer.steer(explicit_turn, [0.5, 0.0, 0.4]) == [0.5, 0.0, 0.4]


def test_steerer_centers_symmetrically_between_side_walls():
    steerer = RangefinderSteerer()
    closer_left = {
        "sensors": {
            "range_front": [5.0],
            "range_front_left": [1.0],
            "range_front_right": [1.6],
            "range_left": [0.5],
            "range_right": [1.1],
        }
    }
    closer_right = {
        "sensors": {
            "range_front": [5.0],
            "range_front_left": [1.6],
            "range_front_right": [1.0],
            "range_left": [1.1],
            "range_right": [0.5],
        }
    }
    left_cmd = steerer.steer(closer_left, [0.5, 0.0, 0.0])
    right_cmd = steerer.steer(closer_right, [0.5, 0.0, 0.0])
    assert left_cmd[0] == pytest.approx(0.5)
    assert right_cmd[0] == pytest.approx(0.5)
    assert left_cmd[2] < 0.0
    assert right_cmd[2] > 0.0
    assert left_cmd[2] == pytest.approx(-right_cmd[2])


def test_steerer_turns_symmetrically_and_latches_until_front_clears():
    steerer_left = RangefinderSteerer()
    open_left = {
        "sensors": {
            "range_front": [0.9],
            "range_front_left": [1.8],
            "range_front_right": [0.8],
            "range_left": [1.5],
            "range_right": [0.7],
        }
    }
    open_right = {
        "sensors": {
            "range_front": [0.9],
            "range_front_left": [0.8],
            "range_front_right": [1.8],
            "range_left": [0.7],
            "range_right": [1.5],
        }
    }
    cmd_left = steerer_left.steer(open_left, [0.5, 0.0, 0.0])
    steerer_right = RangefinderSteerer()
    cmd_right = steerer_right.steer(open_right, [0.5, 0.0, 0.0])
    assert 0.0 < cmd_left[0] < 0.5
    assert cmd_left[0] == pytest.approx(cmd_right[0])
    assert cmd_left[2] > 0.0
    assert cmd_right[2] == pytest.approx(-cmd_left[2])

    # Direction stays latched even if side clearances momentarily equalize while front is blocked.
    ambiguous_close = {
        "sensors": {
            "range_front": [0.5],
            "range_front_left": [0.9],
            "range_front_right": [0.9],
            "range_left": [0.8],
            "range_right": [0.8],
        }
    }
    latched = steerer_left.steer(ambiguous_close, [0.5, 0.0, 0.0])
    assert latched[0] == 0.0
    assert latched[2] == pytest.approx(cmd_left[2])

    # Once front clears, latch resets so a subsequent opposite opening turns the other way.
    clear_ahead = {"sensors": {name: [3.0] for name in RANGE_SENSORS}}
    assert steerer_left.steer(clear_ahead, [0.5, 0.0, 0.0])[2] == 0.0
    assert steerer_left.steer(open_right, [0.5, 0.0, 0.0])[2] < 0.0


def test_go1_robot_control_applies_rangefinder_steering():
    plain_robot = Go1Robot()
    steered_robot = Go1Robot()
    open_robot = Go1Robot()
    plain_targets = plain_robot.control(
        _obs_with_ranges(None), {"velocity_command": [0.5, 0.0, 0.0]}
    )
    open_targets = open_robot.control(
        _obs_with_ranges({name: -1.0 for name in RANGE_SENSORS}),
        {"velocity_command": [0.5, 0.0, 0.0]},
    )
    steered_targets = steered_robot.control(
        _obs_with_ranges(
            {
                "range_front": 0.8,
                "range_front_left": 2.0,
                "range_front_right": 0.7,
                "range_left": 1.6,
                "range_right": 0.6,
            }
        ),
        {"velocity_command": [0.5, 0.0, 0.0]},
    )
    assert open_targets == plain_targets
    assert steered_targets != plain_targets
