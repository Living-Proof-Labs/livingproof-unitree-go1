# SPDX-License-Identifier: Apache-2.0
"""Unitree Go1 robot package for the livingproof simulators."""

from importlib.metadata import version
import os
from pathlib import Path

BUNDLED_DATA = Path(__file__).resolve().parent / "_data"
BUNDLED_ASSETS = Path(__file__).resolve().parent / "_assets"


def _runtime_root() -> Path:
    if not BUNDLED_DATA.is_dir():
        return Path(__file__).resolve().parents[2]
    if override := os.environ.get("LIVINGPROOF_GO1_DATA_ROOT"):
        return Path(override).expanduser().absolute()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "livingproof-unitree-go1" / version("livingproof-unitree-go1")


ROOT = _runtime_root()
