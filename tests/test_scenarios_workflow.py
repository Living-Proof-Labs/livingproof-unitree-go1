# SPDX-License-Identifier: Apache-2.0
"""Packaged Go1 scenario configs, preview helper, and manual scenarios.yml guards (#241)."""

from __future__ import annotations

import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

import livingproof_robot
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "scenarios.yml"
SCENARIOS_DIR = ROOT / "verifier" / "scenarios"
sys.path.insert(0, str(ROOT / "tools"))
import scenario_preview  # noqa: E402

EXPECTED_SCENARIOS = {
    "walk-hallway": {
        "name": "go1-mujoco-walk-hallway",
        "configuration": "playground",
        "scenario": "walk-hallway@0.3.0",
        "world": {"id": "hallway-open", "version": "0.9.0"},
        "duration_s": 27,
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-corner-left": {
        "name": "go1-mujoco-walk-corner-left",
        "configuration": "playground",
        "scenario": "walk-corner-left@0.3.0",
        "world": {"id": "hallway-corner", "version": "0.3.0"},
        "duration_s": 27,
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-corner-right": {
        "name": "go1-mujoco-walk-corner-right",
        "configuration": "playground",
        "scenario": "walk-corner-right@0.2.0",
        "world": {"id": "hallway-corner", "version": "0.3.0"},
        "duration_s": 27,
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-turn-return": {
        "name": "go1-mujoco-walk-hallway-turn-return",
        "configuration": "playground",
        "scenario": "walk-hallway-turn-return@0.2.0",
        "world": {"id": "hallway-open", "version": "0.9.0"},
        "duration_s": 54,
    },
    "walk-hallway-backward-return": {
        "name": "go1-mujoco-walk-hallway-backward-return",
        "configuration": "playground",
        "scenario": "walk-hallway-backward-return@0.2.0",
        "world": {"id": "hallway-open", "version": "0.9.0"},
        "duration_s": 54,
    },
    "walk-corner-turn-return": {
        "name": "go1-mujoco-walk-corner-turn-return",
        "configuration": "playground",
        "scenario": "walk-corner-turn-return@0.1.0",
        "world": {"id": "hallway-corner", "version": "0.3.0"},
        "duration_s": 54,
    },
    "walk-corner-backward-return": {
        "name": "go1-mujoco-walk-corner-backward-return",
        "configuration": "playground",
        "scenario": "walk-corner-backward-return@0.1.0",
        "world": {"id": "hallway-corner", "version": "0.3.0"},
        "duration_s": 54,
    },
    # Phase A doorway and threshold scenarios (#261). Phase A specs omit command, so Go1
    # configs supply Go1's standard forward velocity_command matching walk-hallway.json.
    "walk-hallway-coaming-step-over": {
        "configuration": "playground",
        "scenario": "walk-hallway-coaming-step-over@0.2.0",
        "world": {"id": "hallway-open", "version": "0.10.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-threshold-5cm": {
        "configuration": "playground",
        "scenario": "walk-hallway-threshold-5cm@0.2.0",
        "world": {"id": "hallway-open", "version": "0.11.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-threshold-15cm": {
        "configuration": "playground",
        "scenario": "walk-hallway-threshold-15cm@0.2.0",
        "world": {"id": "hallway-open", "version": "0.12.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-doorway-90cm": {
        "configuration": "playground",
        "scenario": "walk-hallway-doorway-90cm@0.2.0",
        "world": {"id": "hallway-open", "version": "0.13.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-doorway-80cm": {
        "configuration": "playground",
        "scenario": "walk-hallway-doorway-80cm@0.2.0",
        "world": {"id": "hallway-open", "version": "0.14.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-hallway-watertight-doorway": {
        "configuration": "playground",
        "scenario": "walk-hallway-watertight-doorway@0.2.0",
        "world": {"id": "hallway-open", "version": "0.15.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    # Phase B stairs, ramp, and uneven-floor scenarios (#262).
    "climb-stairs-straight": {
        "configuration": "playground",
        "scenario": "climb-stairs-straight@0.2.0",
        "world": {"id": "stairs-straight", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "descend-stairs-straight": {
        "configuration": "playground",
        "scenario": "descend-stairs-straight@0.2.0",
        "world": {"id": "stairs-straight", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-ramp-ada-incline": {
        "configuration": "playground",
        "scenario": "walk-ramp-ada-incline@0.2.0",
        "world": {"id": "ramp-ada", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-ramp-ada-decline": {
        "configuration": "playground",
        "scenario": "walk-ramp-ada-decline@0.2.0",
        "world": {"id": "ramp-ada", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "walk-ramp-industrial-incline": {
        "configuration": "playground",
        "scenario": "walk-ramp-industrial-incline@0.2.0",
        "world": {"id": "ramp-industrial", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
    "hold-ramp-industrial-slope": {
        "configuration": "playground",
        "scenario": "hold-ramp-industrial-slope@0.2.0",
        "world": {"id": "ramp-industrial", "version": "0.2.0"},
    },
    "walk-floor-uneven": {
        "configuration": "playground",
        "scenario": "walk-floor-uneven@0.2.0",
        "world": {"id": "floor-uneven", "version": "0.2.0"},
        "command": {"velocity_command": [0.5, 0, 0]},
    },
}


def test_packaged_scenario_configs_follow_robot_contract():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["entry-points"]["livingproof.robot_scenarios"] == {
        "go1": "lpl_go1.scenarios:scenario_configs_dir"
    }
    force_include = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert force_include["verifier/scenarios"] == "lpl_go1/_scenarios"
    assert not any("_data" in dest for src, dest in force_include.items() if "scenario" in src)

    configs = scenario_preview.load_packaged_configs("go1")
    if hasattr(livingproof_robot, "validate_scenario_configs"):
        assert livingproof_robot.validate_scenario_configs("go1") == configs
    assert set(configs) == set(EXPECTED_SCENARIOS)
    for scenario_id, expected_trial in EXPECTED_SCENARIOS.items():
        cfg = configs[scenario_id]
        assert cfg == {"format": "livingproof-verifier-config/2.0.0", "trial": expected_trial}
        assert "robot" not in cfg["trial"]
        assert "sim" not in cfg["trial"]
        assert "evaluators" not in cfg
        disk = json.loads((SCENARIOS_DIR / f"{scenario_id}.json").read_text(encoding="utf-8"))
        assert disk == cfg


def test_select_scenarios_filters_and_errors_clearly():
    configs = scenario_preview.load_packaged_configs("go1")
    assert scenario_preview.select_scenarios(configs, "") == sorted(EXPECTED_SCENARIOS)
    assert scenario_preview.select_scenarios(configs, "  ") == sorted(EXPECTED_SCENARIOS)
    assert scenario_preview.select_scenarios(configs, "walk-corner-left") == ["walk-corner-left"]
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="walk-corner-left"):
        scenario_preview.select_scenarios(configs, "no-such-scenario")


def test_merge_results_and_assemble_preview_keep_prior_dispatches(tmp_path: Path):
    raw = tmp_path / "raw"
    for idx, name in enumerate(("a", "b"), start=1):
        run_dir = raw / f"art-{name}" / "runs" / f"run-{idx}"
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(json.dumps({"id": f"run-{idx}"}), encoding="utf-8")
    merged = tmp_path / "merged"
    assert scenario_preview.merge_results(raw, merged) == ["run-1", "run-2"]
    assert (merged / "runs" / "run-1" / "run.json").is_file()
    assert (merged / "runs" / "run-2" / "run.json").is_file()

    # Build a fake prior overlay artifact zip containing dispatch 100-1.
    prior_buf = io.BytesIO()
    with zipfile.ZipFile(prior_buf, "w") as zf:
        zf.writestr("100-1/index.html", "<html>prior</html>")
        zf.writestr(
            "runs.json",
            json.dumps(
                [
                    {
                        "dir": "100-1",
                        "run_id": "100",
                        "run_attempt": "1",
                        "commit": "a" * 40,
                        "scenario_filter": "walk-corner-left",
                        "created_at": "2026-12-19T00:00:00Z",
                        "run_url": (
                            "https://github.com/Living-Proof-Labs/livingproof-unitree-go1"
                            "/actions/runs/100"
                        ),
                        "results": [
                            {
                                "id": "run-0",
                                "trial": "go1-mujoco-walk-corner-left",
                                "scenario": "walk-corner-left@0.3.0",
                                "verdict": "FAIL",
                            }
                        ],
                    }
                ]
            ),
        )
        # Non-matching top-level directory must be ignored.
        zf.writestr("ignored/secret.txt", "nope")
    prior_bytes = prior_buf.getvalue()

    report_dir = tmp_path / "report"
    run_manifest = report_dir / "runs" / "run-1" / "run.json"
    run_manifest.parent.mkdir(parents=True)
    run_manifest.write_text(
        json.dumps(
            {
                "id": "run-1",
                "trial": {"name": "go1-mujoco-walk-hallway"},
                "scenario": {"id": "walk-hallway", "version": "0.2.0", "sha256": "0" * 64},
                "verdict": "PASS",
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "index.html").write_text("<html>current</html>", encoding="utf-8")
    (report_dir / "index.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "id": "run-1",
                        "trial": {"name": "go1-mujoco-walk-hallway"},
                        "verdict": "PASS",
                        "manifest": "runs/run-1/run.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    out = tmp_path / "overlay"
    summary = tmp_path / "summary.md"
    sha = "a" * 40

    def fake_get_json(url: str):
        if "/runs?" in url:
            return {
                "workflow_runs": [
                    {
                        "id": 100,
                        "run_attempt": 1,
                        "head_sha": sha,
                        "conclusion": "success",
                        "event": "workflow_dispatch",
                        "head_repository": {
                            "full_name": "Living-Proof-Labs/livingproof-unitree-go1"
                        },
                    }
                ]
            }
        return {
            "artifacts": [
                {
                    "id": 7,
                    "name": "pr-preview-reports",
                    "expired": False,
                    "archive_download_url": "https://example.invalid/prior.zip",
                }
            ]
        }

    scenario_preview.assemble_preview(
        repo="Living-Proof-Labs/livingproof-unitree-go1",
        workflow="scenarios.yml",
        artifact_name="pr-preview-reports",
        head_sha=sha,
        run_id="200",
        run_attempt="1",
        scenario_filter="",
        report_dir=report_dir,
        output_dir=out,
        pr_number="260",
        base_preview_url="https://docs.livingprooflabs.com/livingproof-unitree-go1",
        run_url="https://github.com/Living-Proof-Labs/livingproof-unitree-go1/actions/runs/200",
        verify_result="success",
        summary_file=summary,
        get_json=fake_get_json,
        get_bytes=lambda _url: prior_bytes,
    )
    assert (out / "100-1" / "index.html").read_text(encoding="utf-8") == "<html>prior</html>"
    assert (out / "200-1" / "index.html").read_text(encoding="utf-8") == "<html>current</html>"
    assert not (out / "ignored").exists()
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="./200-1/"' in index_html
    assert 'href="./100-1/"' in index_html
    assert '<a href="../">&larr; Back to PR manual preview</a>' in index_html
    assert "<code>walk-hallway@0.2.0</code>: <strong>PASS</strong>" in index_html
    assert "{'name':" not in index_html
    summary_text = summary.read_text(encoding="utf-8")
    expected_url = (
        "https://docs.livingprooflabs.com/livingproof-unitree-go1/pr/260/scenarios/200-1/"
    )
    assert expected_url in summary_text
    assert "| `walk-hallway@0.2.0` | `go1-mujoco-walk-hallway` | `PASS` | `run-1` |" in summary_text
    assert "{'name':" not in summary_text


def test_extract_prior_dispatches_rejects_traversal_and_symlinks(tmp_path: Path):
    traversal = io.BytesIO()
    with zipfile.ZipFile(traversal, "w") as zf:
        zf.writestr("100-1/../../escape.txt", "evil")
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="Unsafe path"):
        scenario_preview.extract_prior_dispatches(
            traversal.getvalue(), tmp_path / "t1", exclude_dir="200-1"
        )

    symlink = io.BytesIO()
    with zipfile.ZipFile(symlink, "w") as zf:
        info = zipfile.ZipInfo("100-1/link")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="Unsafe entry"):
        scenario_preview.extract_prior_dispatches(
            symlink.getvalue(), tmp_path / "t2", exclude_dir="200-1"
        )


def test_scenarios_workflow_is_manual_non_blocking_and_pinned():
    text = WORKFLOW.read_text(encoding="utf-8")
    doc = yaml.load(text, Loader=yaml.BaseLoader)
    assert list(doc["on"]) == ["workflow_dispatch"]
    assert set(doc["on"]["workflow_dispatch"]["inputs"]) == {"scenario"}
    assert doc["permissions"] == {"contents": "read"}
    assert "secrets." not in text
    assert "write" not in json.dumps(doc["permissions"])
    for job in doc["jobs"].values():
        assert all(v == "read" for v in job.get("permissions", {}).values())
        for step in job.get("steps", []):
            assert "inputs." not in step.get("run", "")
            assert "inputs." not in step.get("uses", "")
            uses = step.get("uses")
            if uses:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}", uses), uses
                assert re.search(rf"uses: {re.escape(uses)} # v\d+\.\d+\.\d+$", text, re.M), uses
    test_wf = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "scenarios.yml" not in test_wf
    assert "Go1 scenario verification" not in test_wf
    assert "LIVINGPROOF_GO1_DATA_ROOT=/opt/livingproof-go1" in text
    assert "python -m lpl_go1.prepare" in text
    assert "/opt/livingproof-go1/.cache/go1-model" in text
    assert "verify-action" in text
    assert "${{ env.RUNTIME_IMAGE }}" in text


def test_scenarios_workflow_uses_report_action():
    text = WORKFLOW.read_text(encoding="utf-8")
    doc = yaml.load(text, Loader=yaml.BaseLoader)
    report_job = doc["jobs"]["report"]
    assert report_job["permissions"] == {"contents": "read", "actions": "read"}
    steps = report_job["steps"]
    names = [s.get("name") for s in steps]
    merge_idx = names.index("Merge recorded results")
    report_idx = names.index("Assemble static report from recorded results")
    overlay_idx = names.index("Assemble non-colliding scenario report overlay")
    assert merge_idx < report_idx < overlay_idx

    merge_step = steps[merge_idx]
    assert "if" not in merge_step
    assert "continue-on-error" not in merge_step
    assert "tools/scenario_preview.py merge-results" in merge_step["run"]
    assert "docker run" not in merge_step["run"]

    report_step = steps[report_idx]
    assert "run" not in report_step
    assert "if" not in report_step
    assert "continue-on-error" not in report_step
    # Match any 40-hex SHA and semver tag comment so Renovate bumps keep passing.
    assert re.fullmatch(
        r"Living-Proof-Labs/report-action@[0-9a-f]{40}",
        report_step["uses"],
    )
    assert re.search(
        rf"uses: {re.escape(report_step['uses'])} # v\d+\.\d+\.\d+$", text, re.MULTILINE
    )
    assert report_step["with"] == {
        "results-dir": "${{ runner.temp }}/go1-results-merged",
        "rebuild-index": "true",
        "output": "${{ runner.temp }}/scenario-report",
        "image": "${{ env.RUNTIME_IMAGE }}",
    }

    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            run = step.get("run", "")
            assert "livingproof results index rebuild" not in run
            assert "livingproof report assemble" not in run


def test_scenarios_workflow_runs_containers_offline(tmp_path: Path):
    import os
    import stat
    import subprocess

    doc = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    verify_steps = doc["jobs"]["verify"]["steps"]
    shim_idx = next(
        i
        for i, step in enumerate(verify_steps)
        if step.get("name") == "Put the overlaid image command first on PATH"
    )
    offline_idx = next(
        i
        for i, step in enumerate(verify_steps)
        if step.get("name") == "Disable network in the overlaid image command shim"
    )
    export_idx = next(
        i
        for i, step in enumerate(verify_steps)
        if step.get("name") == "Export packaged scenario config from the overlaid image"
    )
    verify_idx = next(
        i
        for i, step in enumerate(verify_steps)
        if step.get("name") == "Run verify-action with the go1 robot"
    )
    assert shim_idx < offline_idx < export_idx < verify_idx
    offline_step = verify_steps[offline_idx]
    assert "if" not in offline_step
    assert "continue-on-error" not in offline_step
    export_run = verify_steps[export_idx]["run"]
    assert export_run.count("docker run") == 1
    assert "docker run --rm --network none --entrypoint python" in export_run
    assert re.findall(r"--net(?:work)?(?:[=\s]+\S+)?", export_run) == ["--network none"]
    verify_with = verify_steps[verify_idx].get("with", {})
    assert not (
        {"image", "verifier-version", "packages", "artifacts", "checksums"} & set(verify_with)
    )

    script = offline_step["run"]
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path)}
    bin_dir = tmp_path / "image-bin"
    shim = bin_dir / "livingproof"
    upstream_shim = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "exec docker run --rm -i \\\n"
        '  --user "$(id -u):$(id -g)" \\\n'
        '  "$IMAGE" "$@"\n'
    )

    def run_patcher():
        return subprocess.run(
            ["bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    # Symlinked parent directory fails closed without touching its target.
    real_dir = tmp_path / "real-bin"
    real_dir.mkdir()
    real_shim = real_dir / "livingproof"
    real_shim.write_text(upstream_shim, encoding="utf-8")
    real_shim.chmod(0o644)
    bin_dir.symlink_to(real_dir)
    proc_parent = run_patcher()
    assert proc_parent.returncode != 0
    assert "regular non-symlink directory" in proc_parent.stderr
    assert real_shim.read_text(encoding="utf-8") == upstream_shim
    assert stat.S_IMODE(real_shim.stat().st_mode) == 0o644
    bin_dir.unlink()

    bin_dir.mkdir()

    # Missing shim fails closed.
    proc_missing = run_patcher()
    assert proc_missing.returncode != 0
    assert "regular non-symlink file" in proc_missing.stderr

    # Symlinked shim fails closed without touching its target.
    target = tmp_path / "target"
    target.write_text(upstream_shim, encoding="utf-8")
    target.chmod(0o644)
    shim.symlink_to(target)
    proc_symlink = run_patcher()
    assert proc_symlink.returncode != 0
    assert "regular non-symlink file" in proc_symlink.stderr
    assert target.read_text(encoding="utf-8") == upstream_shim
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    shim.unlink()

    # Matching shim starting at 0o644 gets --network none injected once and becomes 0o755.
    shim.write_text(upstream_shim, encoding="utf-8")
    shim.chmod(0o644)
    proc = run_patcher()
    assert proc.returncode == 0, proc.stderr
    patched = shim.read_text(encoding="utf-8")
    assert patched.count("  --network none \\\n") == 1
    assert stat.S_IMODE(shim.stat().st_mode) == 0o755

    # Already-patched shim passes idempotently and enforces 0o755.
    shim.chmod(0o644)
    proc_repeat = run_patcher()
    assert proc_repeat.returncode == 0, proc_repeat.stderr
    assert shim.read_text(encoding="utf-8") == patched
    assert stat.S_IMODE(shim.stat().st_mode) == 0o755

    # Comments mentioning --network do not block patching.
    shim.write_text(
        upstream_shim.replace("set -euo pipefail\n", "set -euo pipefail\n# note: --network none\n"),
        encoding="utf-8",
    )
    proc_comment = run_patcher()
    assert proc_comment.returncode == 0, proc_comment.stderr
    assert shim.read_text(encoding="utf-8").count("  --network none \\\n") == 1

    # CRLF inputs fail closed uniformly whether unpatched or already patched.
    for crlf_shim in (upstream_shim, patched):
        shim.write_bytes(crlf_shim.replace("\n", "\r\n").encode("utf-8"))
        proc_crlf = run_patcher()
        assert proc_crlf.returncode != 0
        assert "Unexpected CR line ending" in proc_crlf.stderr

    # Drifted shim without the expected docker run marker fails closed.
    shim.write_text('#!/usr/bin/env bash\nexec docker run --rm "$IMAGE" "$@"\n', encoding="utf-8")
    proc_drift = run_patcher()
    assert proc_drift.returncode != 0
    assert "Expected exactly 1 'exec docker run --rm -i" in proc_drift.stderr

    # Prefixed or indented marker fails closed.
    shim.write_text(
        upstream_shim.replace("exec docker run", "  exec docker run"),
        encoding="utf-8",
    )
    proc_prefix = run_patcher()
    assert proc_prefix.returncode != 0
    assert "Expected exactly 1 'exec docker run --rm -i" in proc_prefix.stderr

    # Commented duplicate marker exercises the marker count != 1 check.
    shim.write_text(
        upstream_shim.replace(
            "set -euo pipefail\n", "set -euo pipefail\n# exec docker run --rm -i \\\n"
        ),
        encoding="utf-8",
    )
    proc_comment_marker = run_patcher()
    assert proc_comment_marker.returncode != 0
    assert "Expected exactly 1 'exec docker run --rm -i" in proc_comment_marker.stderr

    # Second docker run call (or duplicate marker) fails closed.
    shim.write_text(upstream_shim + 'docker run --rm "$IMAGE" extra\n', encoding="utf-8")
    proc_second = run_patcher()
    assert proc_second.returncode != 0
    assert "Expected exactly 1 'docker run' line" in proc_second.stderr

    shim.write_text(upstream_shim + upstream_shim.split("\n", 2)[2], encoding="utf-8")
    proc_dup = run_patcher()
    assert proc_dup.returncode != 0
    assert "Expected exactly 1 'docker run' line" in proc_dup.stderr

    # Conflicting, aliased, or misplaced network flags fail closed.
    for bad_shim in (
        upstream_shim.replace("  --user", "  --network bridge \\\n  --user"),
        upstream_shim.replace("  --user", "  --network=none \\\n  --user"),
        upstream_shim.replace("  --user", "  --network \\\n  none \\\n  --user"),
        upstream_shim.replace("  --user", "  --net=host \\\n  --user"),
        upstream_shim.replace("  --user", "  --network none \\\n  --network host \\\n  --user"),
        upstream_shim.replace("  --user", "   --network none \\\n  --user"),
        upstream_shim.replace("  --user", "  --network none\n  --user"),
        upstream_shim.replace('  "$IMAGE"', '  --network none \\\n  "$IMAGE"'),
        upstream_shim + "  --network none \\\n",
    ):
        shim.write_text(bad_shim, encoding="utf-8")
        proc_bad = run_patcher()
        assert proc_bad.returncode != 0
        assert "immediately after docker run" in proc_bad.stderr


def test_renovate_tracks_scenarios_runtime_image():
    renovate = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))
    wf_text = WORKFLOW.read_text(encoding="utf-8")
    matched = []
    for manager in renovate.get("customManagers", []):
        file_patterns = [re.compile(p.strip("/")) for p in manager.get("managerFilePatterns", [])]
        if not any(p.search(".github/workflows/scenarios.yml") for p in file_patterns):
            continue
        for pattern in manager.get("matchStrings", []):
            py_pattern = pattern.replace("(?<", "(?P<")
            for m in re.finditer(py_pattern, wf_text):
                matched.append((manager, m.groupdict()))
    assert len(matched) == 1
    manager, groups = matched[0]
    assert manager["depNameTemplate"] == "ghcr.io/living-proof-labs/livingproof"
    # The manual matrix and required robot verification must exercise the same
    # released image, including its immutable digest. Renovate may advance both.
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", groups["currentValue"])
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", groups["currentDigest"])
    test_workflow = ROOT / ".github" / "workflows" / "test.yml"
    test_doc = yaml.load(test_workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    required_base_images = [
        step["with"]["base-image"]
        for job in test_doc["jobs"].values()
        for step in job.get("steps", [])
        if step.get("with", {}).get("step") == "prepare-image" and "base-image" in step["with"]
    ]
    assert required_base_images == [
        f"{manager['depNameTemplate']}:{groups['currentValue']}@{groups['currentDigest']}"
    ]


def test_scenario_preview_edge_cases(tmp_path: Path):
    # validate_envelope rejects non-finite numbers, non-string keys, and mismatched scenarios.
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="Non-finite"):
        scenario_preview.validate_envelope(
            "walk-hallway",
            {"format": "livingproof-verifier-config/2.0.0", "trial": {"x": float("nan")}},
        )
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="IEEE 754"):
        scenario_preview.validate_envelope(
            "walk-hallway",
            {"format": "livingproof-verifier-config/2.0.0", "trial": {"x": 10**400}},
        )
    with pytest.raises(scenario_preview.ScenarioPreviewError, match="Non-string"):
        scenario_preview.validate_envelope(
            "walk-hallway",
            {"format": "livingproof-verifier-config/2.0.0", "trial": {1: "bad"}},
        )
    for bad_ref in ("walk-other@0.1.0", "walk-hallway@1@2", "walk-hallway@"):
        with pytest.raises(scenario_preview.ScenarioPreviewError, match="mismatched"):
            scenario_preview.validate_envelope(
                "walk-hallway",
                {
                    "format": "livingproof-verifier-config/2.0.0",
                    "trial": {"scenario": bad_ref},
                },
            )

    # write-config exports one valid JSON config.
    cfg_out = tmp_path / "cfg"
    assert (
        scenario_preview.main(
            [
                "write-config",
                "--robot",
                "go1",
                "--scenario",
                "walk-hallway",
                "--output-dir",
                str(cfg_out),
            ]
        )
        == 0
    )
    assert json.loads((cfg_out / "walk-hallway.json").read_text(encoding="utf-8")) == {
        "format": "livingproof-verifier-config/2.0.0",
        "trial": EXPECTED_SCENARIOS["walk-hallway"],
    }

    # find_open_pr_number prefers the lowest open same-repository PR matching head_sha.
    sha = "b" * 40
    repo = "Living-Proof-Labs/livingproof-unitree-go1"
    pulls = [
        {"number": 99, "head": {"sha": sha, "repo": {"full_name": "fork/repo"}}},
        {"number": 42, "head": {"sha": sha, "repo": {"full_name": repo}}},
        {"number": 12, "head": {"sha": sha, "repo": {"full_name": repo}}},
        {"number": 5, "head": {"sha": "c" * 40, "repo": {"full_name": repo}}},
    ]
    assert scenario_preview.find_open_pr_number(repo, sha, lambda _u: pulls) == 12

    # merge_results ignores deeply nested runs/ folders inside evidence.
    raw = tmp_path / "raw"
    good = raw / "art-a" / "runs" / "real-run"
    good.mkdir(parents=True)
    (good / "run.json").write_text('{"id":"real-run"}', encoding="utf-8")
    nested = raw / "art-a" / "runs" / "real-run" / "evidence" / "runs" / "nested"
    nested.mkdir(parents=True)
    (nested / "run.json").write_text('{"id":"nested"}', encoding="utf-8")
    assert scenario_preview.merge_results(raw, tmp_path / "merged") == ["real-run"]

    # Malformed prior runs.json falls back cleanly; dirs missing metadata stay indexed.
    bad_meta = io.BytesIO()
    with zipfile.ZipFile(bad_meta, "w") as zf:
        zf.writestr("100-1/index.html", "ok")
        zf.writestr("runs.json", json.dumps([{"dir": "100-1", "run_id": "bad", "run_attempt": 1}]))
    meta, kept = scenario_preview.extract_prior_dispatches(
        bad_meta.getvalue(), tmp_path / "prior-out", exclude_dir="200-1"
    )
    assert kept == ["100-1"]
    assert (
        meta[0]["dir"] == "100-1" and meta[0]["run_id"] == "100" and meta[0]["run_attempt"] == "1"
    )

    # render_preview_index escapes untrusted text and mentions UNSUPPORTED.
    rendered = scenario_preview.render_preview_index(
        "<repo>",
        sha,
        [
            {
                "dir": "100-1",
                "run_id": "100",
                "run_attempt": "1",
                "scenario_filter": "<script>",
                "created_at": "2026-12-19T00:00:00Z",
                "run_url": "javascript:alert(1)",
                "results": [{"scenario": "<tag>", "verdict": "UNSUPPORTED"}],
            }
        ],
    )
    assert "<script>" not in rendered and "&lt;script&gt;" in rendered
    assert "javascript:" not in rendered
    assert "UNSUPPORTED" in rendered
    summary = scenario_preview.render_summary(
        head_sha=sha,
        run_id="100",
        run_attempt="1",
        scenario_filter="   ",
        results=[{"id": "r1", "trial": "t|1`x\n2", "scenario": "s1", "verdict": "UNSUPPORTED"}],
        verify_result="success",
        base_preview_url="https://docs.livingprooflabs.com/livingproof-unitree-go1",
        pr_number="",
        run_url="https://example.invalid/run/100",
    )
    assert "all packaged scenarios" in summary
    assert "`t\\|1'x 2`" in summary
    assert "UNSUPPORTED" in summary
    assert "not on the default branch" in summary
    assert "living-proof-labs.github.io#222" not in summary

    # Unsafe manifest paths in index.json are ignored instead of escaping report_dir.
    unsafe_report = tmp_path / "unsafe-report"
    unsafe_report.mkdir()
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({"scenario": {"id": "leak", "version": "1.0.0"}}))
    (unsafe_report / "index.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "id": "r1",
                        "trial": {"name": "t1"},
                        "verdict": "PASS",
                        "manifest": "../secret.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rows = scenario_preview.summarize_report_index(unsafe_report)
    assert rows == [{"id": "r1", "trial": "t1", "scenario": "", "verdict": "PASS"}]

    # Non-list or non-dict results entries in prior runs.json are sanitized safely.
    bad_results_zip = io.BytesIO()
    with zipfile.ZipFile(bad_results_zip, "w") as zf:
        zf.writestr("100-1/index.html", "ok")
        zf.writestr(
            "runs.json",
            json.dumps(
                [{"dir": "100-1", "run_id": "100", "run_attempt": "1", "results": ["bad", 123]}]
            ),
        )
    meta2, _ = scenario_preview.extract_prior_dispatches(
        bad_results_zip.getvalue(), tmp_path / "prior-bad-results", exclude_dir="200-1"
    )
    assert meta2[0]["results"] == []

    # find_prior_overlay_url skips non-https download URLs.
    def non_https_get(url: str):
        if "/runs?" in url:
            return {
                "workflow_runs": [
                    {
                        "id": 100,
                        "run_attempt": 1,
                        "head_sha": sha,
                        "conclusion": "success",
                        "event": "workflow_dispatch",
                        "head_repository": {"full_name": repo},
                    }
                ]
            }
        return {
            "artifacts": [
                {
                    "id": 1,
                    "name": "pr-preview-reports",
                    "expired": False,
                    "archive_download_url": "http://example.invalid/insecure.zip",
                }
            ]
        }

    assert (
        scenario_preview.find_prior_overlay_url(
            repo, "scenarios.yml", "pr-preview-reports", sha, 200, non_https_get
        )
        is None
    )


def test_default_branch_report_links_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import os
    import subprocess

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    sha = "d" * 40
    report_dir = tmp_path / "report"
    run_manifest = report_dir / "runs" / "run-1" / "run.json"
    run_manifest.parent.mkdir(parents=True)
    run_manifest.write_text(
        json.dumps(
            {
                "id": "run-1",
                "trial": {"name": "go1-mujoco-walk-hallway"},
                "scenario": {"id": "walk-hallway", "version": "0.2.0"},
                "verdict": "PASS",
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "index.html").write_text("<html>main</html>", encoding="utf-8")
    (report_dir / "index.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "id": "run-1",
                        "verdict": "PASS",
                        "manifest": "runs/run-1/run.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    for label, pr_num, expect_pr_note in (
        ("main-only", "", False),
        ("main-with-matching-pr", "246", True),
    ):
        out = tmp_path / f"out-{label}"
        summary = tmp_path / f"summary-{label}.md"
        rc = scenario_preview.main(
            [
                "assemble-preview",
                "--repo",
                "Living-Proof-Labs/livingproof-unitree-go1",
                "--head-sha",
                sha,
                "--run-id",
                "300",
                "--run-attempt",
                "1",
                "--report-dir",
                str(report_dir),
                "--output-dir",
                str(out),
                "--pr-number",
                pr_num,
                "--run-url",
                "https://github.com/Living-Proof-Labs/livingproof-unitree-go1/actions/runs/300",
                "--verify-result",
                "success",
                "--is-default-branch",
                "--summary-file",
                str(summary),
            ]
        )
        assert rc == 0
        assert (out / "300-1" / "index.html").is_file()
        assert (out / "runs.json").is_file()
        index_html = (out / "index.html").read_text(encoding="utf-8")
        assert '<a href="../">&larr; Back to manual</a>' in index_html
        assert "Back to PR manual preview" not in index_html
        summary_text = summary.read_text(encoding="utf-8")
        assert "https://docs.livingprooflabs.com/livingproof-unitree-go1/scenarios/" in summary_text
        assert (
            "https://docs.livingprooflabs.com/livingproof-unitree-go1/scenarios/300-1/"
            in summary_text
        )
        assert "living-proof-labs.github.io#222" not in summary_text
        if expect_pr_note:
            assert (
                "https://docs.livingprooflabs.com/livingproof-unitree-go1/pr/246/scenarios/"
                in summary_text
            )
        else:
            assert "/pr/" not in summary_text

    # Non-default branch with no open PR also avoids claiming a PR manual preview.
    orphan_html = scenario_preview.render_preview_index(
        "Living-Proof-Labs/livingproof-unitree-go1",
        sha,
        [],
        is_default_branch=False,
        pr_number="",
    )
    assert '<a href="../">&larr; Back to manual</a>' in orphan_html
    assert "Back to PR manual preview" not in orphan_html

    # Execute the actual scenarios.yml step script with a stub python to confirm flag wiring.
    doc = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    step = next(
        s
        for s in doc["jobs"]["report"]["steps"]
        if s.get("name") == "Assemble non-colliding scenario report overlay"
    )
    assert step["env"]["SOURCE_REF"] == "${{ github.ref }}"
    assert step["env"]["DEFAULT_BRANCH"] == "${{ github.event.repository.default_branch }}"

    stub_bin = tmp_path / "stub-bin"
    stub_bin.mkdir()
    args_file = tmp_path / "args.json"
    stub_py = stub_bin / "python"
    stub_py.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "open(os.environ['ARGS_FILE'], 'w').write(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    stub_py.chmod(0o755)
    for source_ref, default_branch, expected_flag in (
        ("refs/heads/main", "main", True),
        ("refs/heads/feature", "main", False),
        ("refs/heads/main", "", False),
    ):
        if args_file.exists():
            args_file.unlink()
        proc = subprocess.run(
            ["bash", "-c", step["run"]],
            env={
                **os.environ,
                "PATH": f"{stub_bin}:{os.environ['PATH']}",
                "ARGS_FILE": str(args_file),
                "GITHUB_REPOSITORY": "Living-Proof-Labs/livingproof-unitree-go1",
                "GITHUB_RUN_ID": "300",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_STEP_SUMMARY": str(tmp_path / "stub-summary.md"),
                "RUNNER_TEMP": str(tmp_path),
                "SOURCE_SHA": sha,
                "SOURCE_REF": source_ref,
                "DEFAULT_BRANCH": default_branch,
                "INPUT_SCENARIO": "",
                "PR_NUMBER": "",
                "VERIFY_RESULT": "success",
                "RUN_URL": "https://example.invalid/run/300",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        recorded = json.loads(args_file.read_text(encoding="utf-8"))
        assert ("--is-default-branch" in recorded) is expected_flag


# Phase A doorway and threshold scenarios (#261). These specs omit ``command``, so the
# verifier records UNSUPPORTED (precondition scenario_supported) unless the robot manifest
# names the scenario id, and Go1's configs supply ``velocity_command`` matching
# walk-hallway.json so Go1 attempts to traverse each doorway and threshold.
PHASE_A_SCENARIOS = (
    "walk-hallway-coaming-step-over",
    "walk-hallway-threshold-5cm",
    "walk-hallway-threshold-15cm",
    "walk-hallway-doorway-90cm",
    "walk-hallway-doorway-80cm",
    "walk-hallway-watertight-doorway",
)


@pytest.mark.parametrize("scenario_id", PHASE_A_SCENARIOS)
def test_phase_a_scenario_is_packaged_and_declared_supported(scenario_id: str):
    """Each Phase A config ships through the robot_scenarios entry point and can run.

    Dropping the config, or dropping its id from manifest.json ``scenarios``, fails here,
    as the verifier would otherwise refuse the scenario before any trial.
    """
    configs = scenario_preview.load_packaged_configs("go1")
    config = livingproof_robot.load_scenario_config("go1", scenario_id)
    assert livingproof_robot.validate_scenario_config(scenario_id, config) == config
    assert config["format"] == "livingproof-verifier-config/2.0.0"
    trial = config["trial"]
    assert trial["configuration"] == "playground"
    assert trial["scenario"].split("@")[0] == scenario_id
    assert trial["world"]["id"] == "hallway-open"
    assert trial["command"] == {"velocity_command": [0.5, 0, 0]}
    assert not {"robot", "sim", "name", "duration_s"} & set(trial)
    assert "evaluators" not in config

    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert scenario_id in manifest["scenarios"]
    assert scenario_id in scenario_preview.select_scenarios(configs, "")


def test_phase_a_configs_pin_the_released_scenario_revision_and_world():
    """Each packaged Phase A config names the scenario revision and world it was released for.

    Reads the installed scenario catalog (livingproof-scenario-parameters) so a config that
    points at another revision, or at a world version the scenario is not defined on, fails.
    """
    parameters = pytest.importorskip("livingproof_scenario_parameters")
    catalog = Path(parameters.__file__).resolve().parent / "scenarios"
    configs = livingproof_robot.load_scenario_configs("go1")
    checked = 0
    for scenario_id in PHASE_A_SCENARIOS:
        spec_path = catalog / scenario_id / "parameters.json"
        if not spec_path.is_file():
            continue
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        trial = configs[scenario_id]["trial"]
        assert trial["scenario"] == f"{spec['scenario']['id']}@{spec['scenario']['revision']}"
        assert trial["world"] == {
            "id": spec["world"]["id"],
            "version": spec["world"]["content_version"],
        }
        checked += 1
    assert checked == len(PHASE_A_SCENARIOS), (
        f"expected all {len(PHASE_A_SCENARIOS)} Phase A specs in installed "
        f"livingproof-scenario-parameters, found {checked}"
    )


# Phase B stairs, ramp, and uneven-floor scenarios (#262). Locomotion scenarios supply Go1's
# standard forward velocity_command (matching walk-hallway.json) because Phase B specs omit
# ``command``; hold-ramp-industrial-slope keeps command omitted (zero/hold).
PHASE_B_WORLDS = {
    "climb-stairs-straight": "stairs-straight",
    "descend-stairs-straight": "stairs-straight",
    "walk-ramp-ada-incline": "ramp-ada",
    "walk-ramp-ada-decline": "ramp-ada",
    "walk-ramp-industrial-incline": "ramp-industrial",
    "hold-ramp-industrial-slope": "ramp-industrial",
    "walk-floor-uneven": "floor-uneven",
}
PHASE_B_SCENARIOS = tuple(PHASE_B_WORLDS)
PHASE_B_HOLD_SCENARIOS = {"hold-ramp-industrial-slope"}


@pytest.mark.parametrize("scenario_id", PHASE_B_SCENARIOS)
def test_phase_b_scenario_is_packaged_and_declared_supported(scenario_id: str):
    """Each Phase B config ships through the robot_scenarios entry point and can run."""
    configs = scenario_preview.load_packaged_configs("go1")
    config = livingproof_robot.load_scenario_config("go1", scenario_id)
    assert livingproof_robot.validate_scenario_config(scenario_id, config) == config
    assert config["format"] == "livingproof-verifier-config/2.0.0"
    trial = config["trial"]
    assert trial["configuration"] == "playground"
    assert trial["scenario"].split("@")[0] == scenario_id
    assert trial["world"]["id"] == PHASE_B_WORLDS[scenario_id]
    assert not {"robot", "sim", "name", "duration_s"} & set(trial)
    if scenario_id in PHASE_B_HOLD_SCENARIOS:
        assert "command" not in trial
    else:
        assert trial["command"] == {"velocity_command": [0.5, 0, 0]}
    assert "evaluators" not in config

    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert scenario_id in manifest["scenarios"]
    assert scenario_id in scenario_preview.select_scenarios(configs, "")


def test_phase_b_configs_pin_the_released_scenario_revision_and_world():
    """Each packaged Phase B config names the scenario revision and world it was released for."""
    parameters = pytest.importorskip("livingproof_scenario_parameters")
    catalog = Path(parameters.__file__).resolve().parent / "scenarios"
    configs = livingproof_robot.load_scenario_configs("go1")
    checked = 0
    for scenario_id in PHASE_B_SCENARIOS:
        spec_path = catalog / scenario_id / "parameters.json"
        if not spec_path.is_file():
            continue
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        trial = configs[scenario_id]["trial"]
        assert trial["scenario"] == f"{spec['scenario']['id']}@{spec['scenario']['revision']}"
        assert trial["world"] == {
            "id": spec["world"]["id"],
            "version": spec["world"]["content_version"],
        }
        checked += 1
    assert checked == len(PHASE_B_SCENARIOS), (
        f"expected all {len(PHASE_B_SCENARIOS)} Phase B specs in installed "
        f"livingproof-scenario-parameters, found {checked}"
    )
