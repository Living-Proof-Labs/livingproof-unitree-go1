# SPDX-License-Identifier: Apache-2.0
"""A prepared Go1 runtime can be read by the user the verifier runs as.

The image build runs prepare as root. verify-action's shim then runs the container
as the host uid, which does not own those files. A mode 0600 copy is unreadable
to that user.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from lpl_go1.prepare import prepare


def _let_others_traverse(path: Path) -> None:
    current = path
    while current != current.parent:
        mode = current.stat().st_mode
        if mode & 0o001 == 0:
            current.chmod(mode | 0o755)
        current = current.parent


def test_prepare_makes_pinned_files_readable_by_another_user(tmp_path, monkeypatch):
    body = b"<mujoco/>"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "playground": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/playground",
                "files": {"robot.xml": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    pkg = tmp_path / "pkg" / "lpl_go1"
    bundled_data = pkg / "_data"
    bundled_data.mkdir(parents=True)
    (bundled_data / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")

    bundled_assets = pkg / "_assets"
    source = bundled_assets / "playground" / "robot.xml"
    source.parent.mkdir(parents=True)
    source.write_bytes(body)
    source.chmod(0o600)

    root = tmp_path / "runtime"
    restricted_dir = root / ".cache" / "playground"
    restricted_dir.mkdir(parents=True)
    restricted_dir.chmod(0o700)
    _let_others_traverse(tmp_path)

    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_DATA", bundled_data)
    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_ASSETS", bundled_assets)
    prepare(root)

    materialized = restricted_dir / "robot.xml"
    assert materialized.stat().st_mode & 0o044 == 0o044
    assert materialized.parent.stat().st_mode & 0o005 == 0o005
    read = subprocess.run(
        ["sudo", "-n", "-u", "nobody", "cat", str(materialized)],
        capture_output=True,
        check=False,
    )
    assert read.returncode == 0, read.stderr
    assert read.stdout == body
