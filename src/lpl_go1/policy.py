# SPDX-License-Identifier: Apache-2.0
"""Run the published Playground ONNX locomotion policy from plain numbers.

Recovered from Living-Proof-Labs/livingproof-sim-mujoco@124a0306e3acf1a30be2ac17a624f43eb6c931b3
(``policy.py`` and ``adapters.playground_joystick``) and adapted to the robot contract
(livingproof-robot ``ControllableRobot``). ``PolicyError``, ``OnnxBackend``, ``ObsTerm``,
``KINDS`` and ``PolicySpec`` and ``playground_joystick`` are the recovered code, with these
changes:

- ``PolicyRunner`` replaces ``OnnxPolicy``. It reads the simulator's step observation
  (plain numbers, see :meth:`PolicyRunner.act`), not a ``mujoco.MjData``, and returns
  position targets by actuator name. It imports no ``mujoco``. The physics loop, the
  ``<position>`` actuator checks and the torque PD stay with the simulator.
- The ``gravity`` term reads a frame-orientation sensor (quaternion ``w x y z``) instead of a
  MuJoCo site, because the step observation carries sensor values, not site matrices.
- Not recovered: the TorchScript backend and ``torch_install_hint`` (the Playground policy is
  ONNX, and the robot imports no torch), ``adapters.rl_gym`` (the stock configuration is not
  part of this skeleton) and the ``pd_torque`` / ``hold`` paths of ``OnnxPolicy``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import math
from pathlib import Path

import numpy as np


class PolicyError(ValueError):
    """The policy, model and spec do not fit together."""


class OnnxBackend:
    """onnxruntime CPU session; stateless."""

    def __init__(self, path: Path, input_name: str, output_name: str | None):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        # One thread, matching torch.set_num_threads(1): identical trials must not
        # fan out across a host-sized pool.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        inputs = {i.name: i for i in self.session.get_inputs()}
        if input_name not in inputs:
            raise PolicyError(f"ONNX model has no input {input_name!r} ({sorted(inputs)})")
        self.input_name = input_name
        self.output_name = output_name or self.session.get_outputs()[0].name
        size = inputs[input_name].shape[-1]
        self.input_size = size if isinstance(size, int) else None

    def reset(self) -> None:
        pass

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        return self.session.run([self.output_name], {self.input_name: obs[None, :]})[0][0]


@dataclass(frozen=True)
class ObsTerm:
    """One observation term, in policy order.

    kind:
      - ``sensor``: the values of model sensor ``source`` in the step observation
      - ``gravity``: world -z in the frame given by the orientation sensor ``source``
        (a ``framequat``: quaternion ``w x y z`` of that frame in the world)
      - ``base_angvel``: not available in the step observation; ``PolicyRunner`` refuses it
      - ``command``: the command vector passed to ``act``
      - ``joint_pos``: joint positions minus ``default_pose``, in policy joint order
      - ``joint_vel``: joint velocities, in policy joint order
      - ``last_action``: the previous raw policy output
      - ``phase``: ``[cos(phase), sin(phase)]`` for each gait offset (see ``PolicySpec``)
    """

    kind: str
    source: str | None = None
    scale: float | Sequence[float] = 1.0


KINDS = {
    "sensor",
    "gravity",
    "base_angvel",
    "command",
    "joint_pos",
    "joint_vel",
    "last_action",
    "phase",
}


@dataclass(frozen=True)
class PolicySpec:
    joints: Sequence[str]  # joint names in policy order (the joint map)
    actuators: Sequence[str]  # position actuator driving each joint, same order
    default_pose: Sequence[float]  # policy order
    action_scale: float | Sequence[float]
    decimation: int  # physics steps per policy step
    obs: Sequence[ObsTerm]
    command_size: int = 3
    history: int = 1  # stacked frames, newest last (oldest repeats the first frame)
    gait_hz: float = 0.0  # phase term only
    gait_offsets: Sequence[float] = field(default_factory=tuple)
    phase_order: str = "cos_sin"  # or "sin_cos"
    actuation: str = "position"  # or "pd_torque"; PolicyRunner runs "position" only
    kp: Sequence[float] = field(default_factory=tuple)  # pd_torque, policy order
    kd: Sequence[float] = field(default_factory=tuple)
    hold: Sequence[tuple[str, str, float, float, float]] = field(default_factory=tuple)
    # pd_torque only: (joint, actuator, target, kp, kd) for joints outside the policy
    target_range: Sequence[tuple[float, float]] = field(default_factory=tuple)
    # physics step index of the first policy tick; later ticks every ``decimation`` steps.
    # Playground's sim2sim loop acts on its 10th control callback (step index 9).
    first_tick: int = 0
    # optional per-joint clamp of policy targets, as a position actuator's ctrlrange does
    input_name: str = "obs"
    output_name: str | None = None  # default: the model's first output


def quaternion_gravity(quaternion: Sequence[float]) -> np.ndarray:
    """World -z expressed in a frame whose orientation is ``quaternion`` (``w x y z``).

    Equal to ``R.T @ [0, 0, -1]`` for the frame's rotation matrix ``R`` (a site's ``xmat``).
    """
    q = np.asarray(quaternion, dtype=np.float64)
    if q.shape != (4,) or not np.isfinite(q).all() or not np.linalg.norm(q) > 0.0:
        raise PolicyError("an orientation sensor must give a finite, non-zero w x y z quaternion")
    w, x, y, z = q / np.linalg.norm(q)
    return -np.array([2.0 * (x * z - w * y), 2.0 * (y * z + w * x), 1.0 - 2.0 * (x * x + y * y)])


class PolicyRunner:
    """Bind an ONNX policy to a :class:`PolicySpec`; ``act`` runs one policy tick.

    Unlike the MuJoCo-bound ``OnnxPolicy`` it was recovered from, this holds no model or
    data. The caller supplies the step observation and receives position targets.
    """

    def __init__(self, policy_path: str | Path, spec: PolicySpec, control_dt_s: float):
        self.spec = spec
        n = len(spec.joints)
        if not (len(spec.actuators) == len(spec.default_pose) == n):
            raise PolicyError("joints, actuators and default_pose must have the same length")
        if not control_dt_s > 0.0:
            raise PolicyError("control_dt_s must be positive")
        if spec.actuation != "position":
            raise PolicyError(
                "PolicyRunner returns position targets; the PD loop runs in the simulator"
            )
        if spec.hold:
            raise PolicyError("hold joints need a torque PD loop, which the simulator owns")
        if spec.phase_order not in ("cos_sin", "sin_cos"):
            raise PolicyError(f"unknown phase_order {spec.phase_order!r}")
        for term in spec.obs:
            if term.kind not in KINDS:
                raise PolicyError(f"unknown observation term {term.kind!r}")
            if term.kind == "base_angvel":
                raise PolicyError("base_angvel is not in the simulator's step observation")
            if term.kind in ("sensor", "gravity") and not term.source:
                raise PolicyError(f"a {term.kind} term needs a sensor name")
        self.n = n
        self.control_dt_s = float(control_dt_s)
        self.default_pose = np.asarray(spec.default_pose, dtype=np.float64)
        if spec.target_range and len(spec.target_range) != n:
            raise PolicyError("target_range needs one (low, high) per policy joint")
        rng = np.asarray(spec.target_range, dtype=np.float64).reshape(-1, 2)
        self._lo, self._hi = (rng[:, 0], rng[:, 1]) if len(rng) else (-np.inf, np.inf)
        self.action_scale = np.broadcast_to(
            np.asarray(spec.action_scale, dtype=np.float64), (n,)
        ).copy()
        self.backend = OnnxBackend(Path(policy_path), spec.input_name, spec.output_name)
        self.reset()

    def reset(self) -> None:
        self.backend.reset()
        self.policy_steps = 0
        self.frame_size = 0  # known after the first observation: sensor terms set their length
        self.last_action = np.zeros(self.n, dtype=np.float32)
        self.target = self.default_pose.copy()
        self.phase = np.asarray(self.spec.gait_offsets, dtype=np.float64)
        self._history: deque[np.ndarray] = deque(maxlen=self.spec.history)

    def frame(self, sensors: Mapping, command: Sequence[float]) -> np.ndarray:
        """One observation frame (no history), float32, in spec order.

        ``sensors`` is the simulator's step observation ``values``: ``sensors[name]`` maps a
        model sensor name to its list of floats, and ``joints[name]`` maps a joint name to
        ``{"position", "velocity"}``.
        """
        parts = []
        for term in self.spec.obs:
            if term.kind == "sensor":
                v = self._sensor(sensors, term.source)
            elif term.kind == "gravity":
                v = quaternion_gravity(self._sensor(sensors, term.source))
            elif term.kind == "command":
                v = np.asarray(command, dtype=np.float64)
                if v.shape != (self.spec.command_size,):
                    raise PolicyError(f"command must have {self.spec.command_size} values")
            elif term.kind == "joint_pos":
                v = self._joints(sensors, "position") - self.default_pose
            elif term.kind == "joint_vel":
                v = self._joints(sensors, "velocity")
            elif term.kind == "last_action":
                v = self.last_action
            else:
                c, s = np.cos(self.phase), np.sin(self.phase)
                v = np.concatenate([c, s] if self.spec.phase_order == "cos_sin" else [s, c])
            parts.append(np.asarray(v, dtype=np.float64) * np.asarray(term.scale))
        return np.concatenate(parts).astype(np.float32)

    @staticmethod
    def _sensor(sensors: Mapping, name: str) -> np.ndarray:
        try:
            return np.asarray(sensors["sensors"][name], dtype=np.float64).reshape(-1)
        except (KeyError, TypeError) as error:
            raise PolicyError(f"the step observation has no sensor {name!r}") from error

    def _joints(self, sensors: Mapping, field_name: str) -> np.ndarray:
        try:
            joints = sensors["joints"]
            return np.array(
                [joints[name][field_name] for name in self.spec.joints], dtype=np.float64
            )
        except (KeyError, TypeError) as error:
            raise PolicyError(
                f"the step observation has no joint {field_name} for {error}"
            ) from error

    def observation(self, sensors: Mapping, command: Sequence[float]) -> np.ndarray:
        frame = self.frame(sensors, command)
        if not self._history:
            self._history.extend([frame] * self.spec.history)
        else:
            self._history.append(frame)
        self.frame_size = frame.size
        return np.concatenate(self._history)

    def act(self, sensors: Mapping, command: Sequence[float]) -> dict[str, float]:
        """Run the policy once; return ``{actuator name: position target}``."""
        obs = self.observation(sensors, command)
        want = self.backend.input_size
        if want is not None and want != obs.size:
            raise PolicyError(
                f"observation spec gives {self.frame_size} x {self.spec.history} history = "
                f"{obs.size}, ONNX input expects {want}"
            )
        out = np.asarray(self.backend(obs), dtype=np.float32)
        if out.shape != (self.n,):
            raise PolicyError(f"policy returns {out.size} actions, spec has {self.n} joints")
        if not np.isfinite(out).all():
            raise PolicyError("policy returned a non-finite action")
        self.last_action = out.copy()
        raw = self.default_pose + self.action_scale * self.last_action
        self.target = np.clip(raw, self._lo, self._hi)
        if self.spec.gait_offsets:
            step = 2 * math.pi * self.spec.gait_hz * self.control_dt_s
            self.phase = np.fmod(self.phase + step + math.pi, 2 * math.pi) - math.pi
        self.policy_steps += 1
        return {name: float(v) for name, v in zip(self.spec.actuators, self.target)}


def playground_joystick(
    *,
    ctrl_dt: float,
    joints: Sequence[str],
    actuators: Sequence[str],
    default_pose: Sequence[float],
    action_scale: float,
    gait_hz: float,
    gait_offsets: Sequence[float],
    linvel_sensor: str,
    gyro_sensor: str,
    orientation_sensor: str,
    actuation: str = "position",
    kp: Sequence[float] = (),
    kd: Sequence[float] = (),
) -> PolicySpec:
    """MuJoCo Playground joystick policies (``experimental/sim2sim``).

    Observation: local linear velocity, gyro, gravity in the IMU frame (from ``orientation_sensor``, a quaternion
    sensor on the IMU site), command,
    q - default, dq, last action, [cos, sin] of each foot's gait phase.
    """
    if not ctrl_dt > 0.0:
        raise ValueError("ctrl_dt must be positive")
    # The robot acts once per control period; the simulator owns the physics step, so there is
    # no decimation here (the recovered ``physics_dt`` argument and ``round(ctrl_dt /
    # physics_dt)`` are gone) and the first call is the first policy tick.
    return PolicySpec(
        joints=list(joints),
        actuators=list(actuators),
        default_pose=list(default_pose),
        action_scale=action_scale,
        decimation=1,
        first_tick=0,
        obs=[
            ObsTerm("sensor", linvel_sensor),
            ObsTerm("sensor", gyro_sensor),
            ObsTerm("gravity", orientation_sensor),
            ObsTerm("command"),
            ObsTerm("joint_pos"),
            ObsTerm("joint_vel"),
            ObsTerm("last_action"),
            ObsTerm("phase"),
        ],
        gait_hz=gait_hz,
        gait_offsets=list(gait_offsets),
        phase_order="cos_sin",
        actuation=actuation,
        kp=list(kp),
        kd=list(kd),
    )
