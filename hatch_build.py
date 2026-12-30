# SPDX-License-Identifier: Apache-2.0
"""Hatchling build hook that bundles checksum-verified Go1 assets into sdist and wheel.

When building from a source distribution that already carries ``src/lpl_go1/_assets``,
every file is verified locally via ``tools/fetch_assets.py`` and no network call is
attempted. When building from a Git checkout without staged assets, ``tools/fetch_assets.py``
fetches and verifies the pinned files once at build time and maps them into
``_assets/<group>/<path>`` in the output archive.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def _load_fetcher(root: Path):
    fetcher_path = root / "tools" / "fetch_assets.py"
    spec = importlib.util.spec_from_file_location("lpl_go1_fetch_assets", fetcher_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load asset fetcher at {fetcher_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable" or self.target_name not in {"wheel", "sdist"}:
            return
        root = Path(self.root)
        pins_doc = json.loads((root / "pins.json").read_text(encoding="utf-8"))
        fetcher = _load_fetcher(root)
        if fetcher.verify_bundled_tree(root, pins_doc):
            return
        items = fetcher.fetch(root)
        prefix = "lpl_go1/_assets" if self.target_name == "wheel" else "src/lpl_go1/_assets"
        force_include = build_data.setdefault("force_include", {})
        for group_name, rel_path, local_path in items:
            force_include[str(local_path)] = f"{prefix}/{group_name}/{rel_path}"
