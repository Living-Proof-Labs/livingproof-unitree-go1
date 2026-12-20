# SPDX-License-Identifier: Apache-2.0
"""The ``go1`` robot for ``livingproof.robots``: a model description and a controller.

``Go1Robot`` implements the livingproof-robot ``Robot`` and ``ControllableRobot`` contracts.
It describes the Playground Go1 model for a simulator to spawn (:meth:`Go1Robot.model`) and
turns the simulator's sensor numbers into actuator position targets (:meth:`Go1Robot.control`).
It knows nothing about any simulator: it imports no ``mujoco``, no ``livingproof_sim*`` and no
``torch``. A simulator drives it, one ``control`` call per control period.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from pathlib import Path
from typing import Any

from livingproof_robot import (
    RobotCapability,
    RobotModel,
    RobotObservation,
    validate_apply_inputs,
    validate_command,
    validate_model,
    validate_observation_values,
    validate_targets,
)

from lpl_go1 import ROOT, controller
from lpl_go1.steering import RangefinderSteerer

VELOCITY_COMMAND = "velocity_command"


class Go1Robot:
    """Unitree Go1 running the Playground joystick policy (the ``playground`` configuration)."""

    def __init__(self, root: Path = ROOT) -> None:
        self._root = Path(root)
        self._runner = None
        self._targets: dict[str, float] = {}
        self._steerer = RangefinderSteerer()
        self._tick = 0
        self._actuators: tuple[str, ...] | None = None

    def capabilities(self) -> list[RobotCapability]:
        return [RobotCapability(name="locomotion", version="1.0")]

    def apply(self, inputs: dict[str, Any]) -> None:
        """Check ``inputs`` against the livingproof-robot schema; nothing else to apply.

        Commands arrive through :meth:`control`.
        """
        validate_apply_inputs(inputs)

    def observe(self) -> RobotObservation:
        """The last targets and the number of ``control`` calls so far."""
        observation = RobotObservation(
            time_s=self._tick * controller.control_dt_s(self._root),
            values={"actuator_targets": dict(self._targets), "tick": self._tick},
        )
        validate_observation_values(observation)
        return observation

    def model(self) -> RobotModel:
        """The Playground Go1, including the ``home`` keyframe the scene defines.

        The pinned robot MJCF has no keyframes. The returned file includes that MJCF and
        adds the keyframe, which is what a simulator loads. The included file is present
        once the runtime is prepared.
        """
        path, digest = controller.described_model(self._root)
        model = RobotModel(
            format="mjcf",
            path=str(path),
            sha256=digest,
            base_body=controller.BASE_BODY,
            keyframe=controller.KEYFRAME,
            actuators=controller.actuators(self._root),
            sensors=controller.SENSORS,
            control_dt_s=controller.control_dt_s(self._root),
        )
        validate_model(model)
        return model

    def control(self, sensors: Mapping[str, Any], command: Mapping[str, Any]) -> dict[str, float]:
        """Run the policy once; return position targets keyed by actuator name.

        The command and the returned targets are checked against the livingproof-robot
        schemas: an unknown command key or a target for an unknown actuator raises
        ``RobotSchemaError``.

        ``sensors`` is the simulator's step observation ``values``: ``sensors["sensors"]``
        maps the model sensor names in :meth:`model` to lists of floats, and
        ``sensors["joints"]`` maps each joint name to ``{"position", "velocity"}``.
        ``command["velocity_command"]`` is ``[vx, vy, yaw rate]``; it defaults to zero.
        """
        validate_command(command or {})
        velocity = (command or {}).get(VELOCITY_COMMAND, (0.0, 0.0, 0.0))
        try:
            velocity = [float(v) for v in velocity]
        except (TypeError, ValueError) as error:
            raise ValueError(f"{VELOCITY_COMMAND} must be three numbers") from error
        if len(velocity) != 3 or not all(math.isfinite(v) for v in velocity):
            raise ValueError(f"{VELOCITY_COMMAND} must be three finite numbers [vx, vy, yaw rate]")
        if self._runner is None:
            self._runner = controller.runner(self._root)
        steered = self._steerer.steer(sensors, velocity)
        targets = self._runner.act(sensors, steered)
        if self._actuators is None:
            self._actuators = tuple(controller.actuators(self._root))
        validate_targets(targets, self._actuators)
        self._targets = targets
        self._tick += 1
        return dict(targets)


def make_robot() -> Go1Robot:
    """The ``livingproof.robots`` entry point (``go1``); takes no arguments."""
    return Go1Robot()
