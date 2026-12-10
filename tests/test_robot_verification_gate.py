# SPDX-License-Identifier: Apache-2.0
"""Robot verification gate requires the test matrix and the recorded Go1 run."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
DOC = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def _gate():
    found = [
        (job_id, job)
        for job_id, job in DOC["jobs"].items()
        if job.get("name") == "Robot verification gate"
    ]
    assert len(found) == 1
    return found[0]


def test_the_gate_requires_test_and_the_recorded_go1_run_only():
    job_id, gate = _gate()
    assert job_id == "verification-gate"
    verify = [
        name for name, job in DOC["jobs"].items() if job.get("name") == "Verify the Go1 robot"
    ]
    assert verify == ["verify"]
    assert gate["needs"] == ["test", "verify"]
    assert "report" not in gate["needs"]
    assert "reports-site" not in gate["needs"]
    assert gate["if"] == "always()"
    assert "report" not in DOC["jobs"]
    assert "reports-site" not in DOC["jobs"]
    assert not (ROOT / ".github/workflows/reports.yml").exists()
    env = gate["steps"][0]["env"]
    assert env["TEST_RESULT"] == "${{ needs.test.result }}"
    assert env["VERIFY_RESULT"] == "${{ needs.verify.result }}"
    assert "REPORT_RESULT" not in env
    assert "SITE_RESULT" not in env
    run = gate["steps"][0]["run"]
    assert 'test "$TEST_RESULT" = success' in run
    assert 'test "$VERIFY_RESULT" = success' in run
    assert "REPORT_RESULT" not in run
    assert "SITE_RESULT" not in run


def test_the_gate_command_fails_closed_on_every_event():
    _, gate = _gate()
    command = gate["steps"][0]["run"]
    results = ("success", "failure", "cancelled", "skipped")
    for event in ("pull_request", "merge_group", "push"):
        for test_result in results:
            for verify_result in results:
                done = subprocess.run(
                    ["bash", "-eu", "-c", command],
                    env={
                        **os.environ,
                        "EVENT_NAME": event,
                        "TEST_RESULT": test_result,
                        "VERIFY_RESULT": verify_result,
                        "REPORT_RESULT": "success",
                        "SITE_RESULT": "success",
                    },
                    capture_output=True,
                )
                expect = test_result == "success" and verify_result == "success"
                assert (done.returncode == 0) is expect, (event, test_result, verify_result)
