# SPDX-License-Identifier: Apache-2.0
"""The manual build lists tasks with go-task before it renders them.

An empty ``tasks:`` map makes ``task --list --json`` exit 1, which stops
``tools/docs/build.py``. This checks the Taskfile go-task actually loads.
"""

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class TaskfileTests(unittest.TestCase):
    def test_taskfile_is_listable(self):
        listed = subprocess.run(
            ["task", "--list", "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(listed.returncode, 0, listed.stderr)
        payload = json.loads(listed.stdout)
        names = [item["name"] for item in payload["tasks"]]
        self.assertIn("prepare", names)
        summary = subprocess.run(
            ["task", "--summary", "prepare"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(summary.returncode, 0, summary.stderr)
        self.assertIn("lpl_go1.prepare", summary.stdout)
