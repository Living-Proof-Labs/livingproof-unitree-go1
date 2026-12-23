# SPDX-License-Identifier: Apache-2.0
"""The robot package registers ``go1`` and configurations.

The package does not carry a verification lock, a repin task, or a scenario
evidence entry point. The repository records its trial separately in CI.
The legacy MuJoCo adapter is not the entry point.
"""

import importlib.util
import re
import tomllib
from pathlib import Path

import lpl_go1
from lpl_go1 import ROOT
from lpl_go1.robot import Go1Robot


def test_declared_provider_is_the_go1_entry_point():
    """The robot loads by name. There is no legacy adapter table."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["entry-points"]["livingproof.robots"] == {
        "go1": "lpl_go1.robot:make_robot"
    }
    assert "livingproof" not in pyproject.get("tool", {})
    assert importlib.import_module("lpl_go1.robot").make_robot is not None


def test_there_is_no_verification_lock_or_evidence_entry_point():
    assert not (ROOT / "verification.lock.json").exists()
    assert not (ROOT / "tools/repin.py").exists() and not (ROOT / "tools/pr_comment.py").exists()
    assert not (ROOT / "src/lpl_go1/scenario.py").exists()
    assert not (ROOT / "src/lpl_go1/evidence.py").exists()
    assert importlib.util.find_spec("lpl_go1.evidence") is None
    assert importlib.util.find_spec("lpl_go1.scenario") is None


def test_test_workflow_runs_on_pull_request():
    """CI runs the suite on pull requests. The old scenario workflow is gone."""
    path = ROOT / ".github/workflows/test.yml"
    body = "\n".join(
        line for line in path.read_text().splitlines() if not line.lstrip().startswith("#")
    )
    assert re.search(r"^on:\n(?:[ \t].*\n)*?[ \t]*pull_request:\n", body, re.M)
    assert re.search(
        r"^on:\n(?:[ \t].*\n)*?[ \t]*push:\n(?:[ \t].*\n)*?[ \t]*branches: \[main\]\n", body, re.M
    )
    assert "ubuntu-24.04" in body and "ubuntu-24.04-arm" in body
    permissions = re.search(r"^permissions:\n((?:  .+\n)+)", body, re.M)
    assert permissions is not None and permissions.group(1).strip() == "contents: read"
    assert "uv run --no-sync ruff check ." in body
    assert "uv run --no-sync ruff format --check ." in body
    assert "uv run --no-sync pytest tests" in body
    assert "secrets." not in body
    # The verify job uploads one results folder. No other upload step.
    assert body.count("uses: actions/upload-artifact@") == 1
    docs = (ROOT / ".github/workflows/docs.yml").read_text()
    for action in (
        "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
        "actions/setup-python@e797f83bcb11b83ae66e0230d6156d7c80228e7c",
    ):
        assert action in body and action in docs
    assert "workflow_call" not in body
    assert "uses: Living-Proof-Labs/capability-verifier/" not in body
    assert not (ROOT / ".github/workflows/verify.yml").exists()
    assert sorted(p.name for p in (ROOT / ".github/workflows").iterdir()) == [
        "dispatch-pypi.yml",
        "docs.yml",
        "manual-previews.yml",
        "publish-pypi.yml",
        "release.yml",
        "scenarios.yml",
        "test.yml",
    ]


def test_robot_repository_does_no_grading():
    package = Path(lpl_go1.__file__).parent
    for name in ("clearance.py", "stats.py", "adapter.py", "evidence.py", "scenario.py"):
        assert not (package / name).exists(), name
    for name in ("evaluate", "grade", "compare", "interval", "world", "drive"):
        assert not hasattr(Go1Robot, name), name
    for path in package.glob("*.py"):
        text = path.read_text()
        assert "def grade" not in text, path.name
        if path.name == "health.py":
            # The livingproof.health_adapters contract names the adapter method evaluate()
            # (livingproof-health docs/health-adapters.md). It reports advisory health items
            # and never a verdict.
            assert "PASS" not in text and "FAIL" not in text
            continue
        assert "def evaluate" not in text, path.name


def test_ci_runs_the_provider_without_repin_or_evidence_tasks():
    taskfile = (ROOT / "Taskfile.yml").read_text()
    for generic in ("setup", "fetch", "check", "test", "evidence", "repin", "repin:check", "stand"):
        assert f"\n  {generic}:\n" not in taskfile, generic
