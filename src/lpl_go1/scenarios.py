# SPDX-License-Identifier: Apache-2.0
"""Expose packaged scenario verification configs without initializing the robot."""

from __future__ import annotations

from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path


def scenario_configs_dir() -> Traversable:
    """Return the flat directory containing packaged ``<scenario-id>.json`` configs."""
    packaged = resources.files("lpl_go1") / "_scenarios"
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[2] / "verifier" / "scenarios"
