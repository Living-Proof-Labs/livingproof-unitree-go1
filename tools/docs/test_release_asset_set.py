# SPDX-License-Identifier: Apache-2.0
"""Run both Go1 immutable release asset guards on inert local fixtures."""

from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"


class ReleaseAssetsTest(unittest.TestCase):
    def test_both_boundaries_reject_extra_archives_and_changed_original_bytes(self):
        jobs = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)["jobs"]
        steps = [
            next(s for s in jobs[job]["steps"] if "exact sealed release set" in s.get("name", ""))
            for job in ("package", "assemble")
        ]
        self.assertEqual(steps[0]["run"], steps[1]["run"])
        self.assertEqual(
            steps[1]["env"]["EXPECTED_CHECKSUMS"], "${{ needs.package.outputs.checksums }}"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            filenames = (
                "livingproof_unitree_go1-1.2.3-py3-none-any.whl",
                "livingproof_unitree_go1-1.2.3.tar.gz",
            )
            for name in filenames:
                (root / name).write_bytes(name.encode())
            seal = "\n".join(
                f"{sha256((root / name).read_bytes()).hexdigest()}  {name}" for name in filenames
            )
            manifest = root / "SHA256SUMS"
            for step in steps:
                with self.subTest(step=step["name"]):

                    def run():
                        create = step["env"].get("CREATE_MANIFEST", "false")
                        if create == "true":
                            manifest.unlink(missing_ok=True)
                        else:
                            manifest.write_text(seal + "\n")
                        return subprocess.run(
                            ["bash", "-e", "-c", step["run"]],
                            cwd=root,
                            env=dict(
                                os.environ,
                                VERSION="1.2.3",
                                EXPECTED_CHECKSUMS=seal,
                                CREATE_MANIFEST=create,
                            ),
                            capture_output=True,
                            text=True,
                            check=False,
                        )

                    self.assertEqual(run().returncode, 0)
                    self.assertEqual(manifest.read_text(), seal + "\n")
                    extra = root / "unexpected.whl"
                    extra.write_bytes(b"inert extra file")
                    rejected = run()
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn("Unexpected Go1 release asset set", rejected.stderr)
                    extra.unlink()
                    original = root / filenames[0]
                    original.write_bytes(b"inert changed file")
                    rejected = run()
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn("differ from the pre-smoke seal", rejected.stderr)
                    original.write_bytes(filenames[0].encode())
