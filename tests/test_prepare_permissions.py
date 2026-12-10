# SPDX-License-Identifier: Apache-2.0
"""A prepared Go1 runtime can be read by the user the verifier runs as.

The image build runs prepare as root. verify-action's shim then runs the container
as the host uid, which does not own those files. A mode 0600 download is unreadable
to that user.
"""

from __future__ import annotations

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
    root = tmp_path / "runtime"
    root.mkdir()
    _let_others_traverse(tmp_path)
    hidden = root / ".cache" / "playground" / "robot.xml"

    def fetch(path):
        hidden.parent.mkdir(parents=True)
        hidden.write_bytes(b"<mujoco/>")
        hidden.chmod(0o600)
        hidden.parent.chmod(0o700)
        return [hidden]

    monkeypatch.setattr("lpl_go1.prepare.pins.fetch", fetch)
    prepare(root)

    assert hidden.stat().st_mode & 0o044 == 0o044
    assert hidden.parent.stat().st_mode & 0o005 == 0o005
    read = subprocess.run(
        ["sudo", "-n", "-u", "nobody", "cat", str(hidden)],
        capture_output=True,
        check=False,
    )
    assert read.returncode == 0, read.stderr
    assert read.stdout == b"<mujoco/>"
