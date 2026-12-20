# SPDX-License-Identifier: Apache-2.0
"""Scenario-neutral reactive steering from horizontal rangefinders on ``trunk``.

The Go1 locomotion policy tracks a body-frame velocity command ``[vx, vy, yaw_rate]``.
When a caller commands forward walking with zero yaw rate and the simulator supplies
readings for the five horizontal rangefinders mounted on ``trunk``,
:class:`RangefinderSteerer` applies two simple, symmetric, local reflexes:

1. **Corridor centering:** when the forward path is open, apply a gentle yaw rate
   proportional to the left/right clearance imbalance so the robot stays centered
   between nearby lateral obstacles.
2. **Obstacle avoidance:** when an obstacle appears directly ahead, slow forward
   speed proportionally to forward clearance and turn toward the more open side,
   latching the chosen turn direction until the forward path clears again.

When rangefinder readings are absent, when the robot is not commanded forward
(``vx <= 0``), or when the caller commands an explicit non-zero yaw rate, the
incoming velocity command passes through unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import Any

RANGE_SENSOR_BODY = "trunk"
# Mounted above the trunk collision box/cylinders (max z = +0.058 m) so all five
# horizontal rays clear the body and leg geoms without self-occlusion.
RANGE_SITE_POS = "0.0 0.0 0.15"

RANGE_FRONT = "range_front"
RANGE_FRONT_LEFT = "range_front_left"
RANGE_FRONT_RIGHT = "range_front_right"
RANGE_LEFT = "range_left"
RANGE_RIGHT = "range_right"

# MuJoCo rangefinders cast along each site's local +z axis.
RANGE_SENSOR_SITES: tuple[tuple[str, str], ...] = (
    (RANGE_FRONT, "1 0 0"),
    (RANGE_FRONT_LEFT, "0.70710678 0.70710678 0"),
    (RANGE_FRONT_RIGHT, "0.70710678 -0.70710678 0"),
    (RANGE_LEFT, "0 1 0"),
    (RANGE_RIGHT, "0 -1 0"),
)
RANGE_SENSORS: tuple[str, ...] = tuple(name for name, _ in RANGE_SENSOR_SITES)

# MuJoCo reports -1 when a rangefinder ray hits nothing; treat as far open space.
OPEN_RANGE_M = 10.0

# Symmetric reactive steering gains and thresholds (local clearances only).
SIDE_CLIP_M = 1.6
DIAG_CLIP_M = 2.0
FRONT_TURN_M = 1.25
FRONT_STOP_M = 0.55
TURN_COMMIT_THRESHOLD_M = 0.12
TURN_YAW_RATE = 0.85
SIDE_CENTER_GAIN = 0.6
DIAG_CENTER_GAIN = 0.2
MAX_CENTER_YAW_RATE = 0.35


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _read_range(sensor_values: Mapping[str, Any], name: str) -> float | None:
    raw = sensor_values.get(name)
    if raw is None:
        return None
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        if not raw:
            return None
        value = float(raw[0])
    else:
        value = float(raw)
    if not math.isfinite(value):
        return None
    if value < 0.0:
        return OPEN_RANGE_M
    return value


class RangefinderSteerer:
    """Stateful reactive steering filter over the five horizontal rangefinders."""

    def __init__(self) -> None:
        self._turn_direction = 0.0

    def reset(self) -> None:
        self._turn_direction = 0.0

    def steer(self, sensors: Mapping[str, Any], velocity: Sequence[float]) -> list[float]:
        vx, vy, yaw_rate = float(velocity[0]), float(velocity[1]), float(velocity[2])
        if vx <= 0.0 or abs(yaw_rate) > 1e-6:
            return [vx, vy, yaw_rate]

        sensor_values = sensors.get("sensors")
        if not isinstance(sensor_values, Mapping):
            return [vx, vy, yaw_rate]

        readings = [_read_range(sensor_values, name) for name in RANGE_SENSORS]
        if any(value is None for value in readings):
            return [vx, vy, yaw_rate]

        front, front_left, front_right, left, right = (float(v) for v in readings)
        clipped_left = min(left, SIDE_CLIP_M)
        clipped_right = min(right, SIDE_CLIP_M)
        clipped_front_left = min(front_left, DIAG_CLIP_M)
        clipped_front_right = min(front_right, DIAG_CLIP_M)
        openness_diff = (clipped_left - clipped_right) + 0.7 * (
            clipped_front_left - clipped_front_right
        )

        if front < FRONT_TURN_M:
            if self._turn_direction == 0.0 and abs(openness_diff) > TURN_COMMIT_THRESHOLD_M:
                self._turn_direction = 1.0 if openness_diff > 0.0 else -1.0
            direction = (
                self._turn_direction
                if self._turn_direction != 0.0
                else (1.0 if openness_diff >= 0.0 else -1.0)
            )
            steered_yaw = direction * TURN_YAW_RATE
            if front <= FRONT_STOP_M:
                steered_vx = 0.0
            else:
                scale = (front - FRONT_STOP_M) / (FRONT_TURN_M - FRONT_STOP_M)
                steered_vx = vx * scale
            return [steered_vx, vy, steered_yaw]

        self._turn_direction = 0.0
        center_yaw = _clamp(
            SIDE_CENTER_GAIN * (clipped_left - clipped_right)
            + DIAG_CENTER_GAIN * (clipped_front_left - clipped_front_right),
            -MAX_CENTER_YAW_RATE,
            MAX_CENTER_YAW_RATE,
        )
        return [vx, vy, center_yaw]
