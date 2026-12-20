# SPDX-License-Identifier: Apache-2.0
"""Helpers for the manual Go1 scenario verification workflow and PR previews.

Pure standard library so the workflow can run it directly on the GitHub Actions
host or inside the pinned runtime image without adding runtime dependencies.
"""

from __future__ import annotations

import argparse
import html
import importlib.metadata
import io
import json
import math
import os
import re
import shutil
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

API = "https://api.github.com"
SCENARIO_CONFIGS_GROUP = "livingproof.robot_scenarios"
ROBOT_NAME = "go1"
SAFE_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
BAD_TEXT_RE = re.compile(r"[\s\x00-\x1f\x7f]")
VERSION_RE = re.compile(r"^[^\s@\x00-\x1f\x7f]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
POS_INT_RE = re.compile(r"^[1-9][0-9]*$")
DISPATCH_DIR_RE = re.compile(r"^[1-9][0-9]*-[1-9][0-9]*$")
MAX_PRIOR_DISPATCHES = 19
MAX_PRIOR_FILES = 5000
MAX_PRIOR_BYTES = 250 * 1024 * 1024
MAX_RUNS_JSON_BYTES = 5 * 1024 * 1024
PAGE_SIZE = 100
MAX_PAGES = 10


class ScenarioPreviewError(RuntimeError):
    """Raised when scenario selection, config export, or preview assembly fails."""


class _NoAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req.remove_header("Authorization")
        return new_req


_OPENER = urllib.request.build_opener(_NoAuthRedirectHandler)


def _github_request(url: str, token: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "livingproof-unitree-go1-scenarios",
        },
    )
    with _OPENER.open(req, timeout=30) as resp:
        return resp.read()


def make_client(token: str) -> tuple[Callable[[str], Any], Callable[[str], bytes]]:
    def get_json(url: str) -> Any:
        return json.loads(_github_request(url, token).decode("utf-8"))

    def get_bytes(url: str) -> bytes:
        return _github_request(url, token)

    return get_json, get_bytes


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ScenarioPreviewError(f"Duplicate JSON key {key!r}.")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise ScenarioPreviewError(f"Non-finite JSON constant {token!r} is not allowed.")


def _check_finite_numbers(value: Any, path: str) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        try:
            as_float = float(value)
        except OverflowError as exc:
            raise ScenarioPreviewError(f"Integer out of IEEE 754 range at {path}.") from exc
        if not math.isfinite(as_float):
            raise ScenarioPreviewError(f"Non-finite number at {path}.")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ScenarioPreviewError(f"Non-finite number at {path}.")
        return value
    if isinstance(value, list):
        return [_check_finite_numbers(item, f"{path}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, Mapping):
        checked: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ScenarioPreviewError(f"Non-string JSON key {k!r} at {path}.")
            checked[k] = _check_finite_numbers(v, f"{path}.{k}")
        return checked
    raise ScenarioPreviewError(f"Unsupported JSON value at {path}.")


def validate_envelope(scenario_id: str, config: Any) -> dict[str, Any]:
    """Validate the minimal livingproof-robot scenario config envelope."""
    if not SAFE_NAME_RE.fullmatch(scenario_id):
        raise ScenarioPreviewError(f"Invalid scenario identifier {scenario_id!r}.")
    if not isinstance(config, dict):
        raise ScenarioPreviewError(f"Scenario config {scenario_id!r} must be a JSON object.")
    _check_finite_numbers(config, scenario_id)
    fmt = config.get("format")
    if not isinstance(fmt, str) or not fmt or BAD_TEXT_RE.search(fmt):
        raise ScenarioPreviewError(
            f"Scenario config {scenario_id!r} must include a valid string 'format'."
        )
    trial = config.get("trial")
    if not isinstance(trial, dict):
        raise ScenarioPreviewError(f"Scenario config {scenario_id!r} must include object 'trial'.")
    if "scenario" in trial:
        declared = trial["scenario"]
        if not isinstance(declared, str) or not declared:
            raise ScenarioPreviewError(
                f"Scenario config {scenario_id!r} has invalid 'trial.scenario'."
            )
        if "@" in declared:
            base, version = declared.split("@", 1)
            if base != scenario_id or not VERSION_RE.fullmatch(version):
                raise ScenarioPreviewError(
                    f"Scenario config {scenario_id!r} declares mismatched scenario {declared!r}."
                )
        elif declared != scenario_id:
            raise ScenarioPreviewError(
                f"Scenario config {scenario_id!r} declares mismatched scenario {declared!r}."
            )
    return config


def load_packaged_configs(robot: str = ROBOT_NAME) -> dict[str, dict[str, Any]]:
    """Read and validate scenario configs from the installed robot entry point."""
    matches = list(importlib.metadata.entry_points(group=SCENARIO_CONFIGS_GROUP, name=robot))
    if len(matches) != 1:
        raise ScenarioPreviewError(
            f"Expected exactly one {SCENARIO_CONFIGS_GROUP!r} entry point for {robot!r}, "
            f"found {len(matches)}."
        )
    provider = matches[0].load()
    root = provider()
    if not root.is_dir():
        raise ScenarioPreviewError(f"Scenario config directory for {robot!r} does not exist.")
    root_path = Path(str(root)) if isinstance(root, Path) else None
    configs: dict[str, dict[str, Any]] = {}
    for child in sorted(root.iterdir(), key=lambda item: item.name):
        name = child.name
        if not name or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
            raise ScenarioPreviewError(f"Unsafe entry name {name!r} in scenario directory.")
        if not name.endswith(".json"):
            continue
        stem = name[:-5]
        if not SAFE_NAME_RE.fullmatch(stem):
            raise ScenarioPreviewError(f"Invalid packaged scenario filename {name!r}.")
        if root_path is not None:
            candidate = root_path / name
            if candidate.is_symlink() or not candidate.is_file():
                raise ScenarioPreviewError(f"Refusing non-regular scenario file {name!r}.")
            resolved = candidate.resolve()
            if resolved.parent != root_path.resolve():
                raise ScenarioPreviewError(f"Scenario file {name!r} escapes config directory.")
            raw = candidate.read_text(encoding="utf-8")
        else:
            if not child.is_file():
                raise ScenarioPreviewError(f"Refusing non-file scenario resource {name!r}.")
            raw = child.read_text(encoding="utf-8")
        parsed = json.loads(
            raw,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
        configs[stem] = validate_envelope(stem, parsed)
    if not configs:
        raise ScenarioPreviewError(f"No packaged scenario configs found for {robot!r}.")
    return configs


def select_scenarios(configs: Mapping[str, Any], requested: str) -> list[str]:
    """Return sorted scenario IDs for a blank filter or validate one requested ID."""
    available = sorted(configs)
    if not available:
        raise ScenarioPreviewError("No packaged scenarios are available.")
    selected = requested.strip()
    if not selected:
        return available
    if selected not in configs:
        listed = ", ".join(available)
        raise ScenarioPreviewError(f"Unknown scenario {selected!r}. Available scenarios: {listed}.")
    return [selected]


def _write_github_output(path: Path | None, values: Mapping[str, str]) -> None:
    lines = "".join(f"{key}={value}\n" for key, value in values.items())
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(lines)
    else:
        sys.stdout.write(lines)


def _paginate(get_json: Callable[[str], Any], url: str, key: str | None = None) -> list[Any]:
    sep = "&" if "?" in url else "?"
    items: list[Any] = []
    for page in range(1, MAX_PAGES + 1):
        payload = get_json(f"{url}{sep}per_page={PAGE_SIZE}&page={page}")
        batch = payload if key is None else payload.get(key, [])
        items.extend(batch)
        if len(batch) < PAGE_SIZE:
            return items
    raise ScenarioPreviewError(f"Too many pages returned from {url}.")


def find_open_pr_number(repo: str, head_sha: str, get_json: Callable[[str], Any]) -> int | None:
    """Return the lowest open same-repository PR number whose head equals head_sha."""
    if not SHA_RE.fullmatch(head_sha):
        raise ScenarioPreviewError(f"Invalid commit SHA {head_sha!r}.")
    pulls = _paginate(get_json, f"{API}/repos/{repo}/pulls?state=open")
    matching = sorted(
        pr["number"]
        for pr in pulls
        if isinstance(pr.get("number"), int)
        and (pr.get("head") or {}).get("sha") == head_sha
        and ((pr.get("head") or {}).get("repo") or {}).get("full_name") == repo
    )
    return matching[0] if matching else None


def _assert_no_symlinks(root: Path) -> None:
    if root.is_symlink() or not root.is_dir():
        raise ScenarioPreviewError(f"Expected a real directory: {root}")
    for entry in root.rglob("*"):
        if entry.is_symlink():
            raise ScenarioPreviewError(f"Refusing symlink inside {entry}")


def merge_results(raw_dir: Path, merged_dir: Path) -> list[str]:
    """Merge per-scenario ``runs/<id>/`` trees from downloaded artifacts into one store."""
    _assert_no_symlinks(raw_dir)
    if merged_dir.exists():
        shutil.rmtree(merged_dir)
    target_runs = merged_dir / "runs"
    target_runs.mkdir(parents=True, exist_ok=True)
    found: dict[str, Path] = {}
    for run_json in sorted(raw_dir.glob("*/runs/*/run.json")):
        run_folder = run_json.parent
        _assert_no_symlinks(run_folder)
        run_id = run_folder.name
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run_id):
            raise ScenarioPreviewError(f"Unsafe run directory name {run_id!r}.")
        if run_id in found:
            raise ScenarioPreviewError(f"Duplicate run id {run_id!r} across downloaded artifacts.")
        found[run_id] = run_folder
    if not found:
        raise ScenarioPreviewError(f"No recorded run folders found under {raw_dir}.")
    for run_id, source in sorted(found.items()):
        shutil.copytree(source, target_runs / run_id, symlinks=False)
    return sorted(found)


def _validate_zip_member(name: str, target_root: Path, *, is_dir: bool) -> Path:
    if "\x00" in name or "\\" in name:
        raise ScenarioPreviewError(f"Unsafe path in archive: {name!r}")
    posix = PurePosixPath(name)
    win = PureWindowsPath(name)
    if posix.is_absolute() or win.is_absolute() or win.drive or ".." in posix.parts:
        raise ScenarioPreviewError(f"Unsafe path in archive: {name!r}")
    dest = (target_root / Path(*posix.parts)).resolve()
    if dest != target_root and target_root not in dest.parents:
        raise ScenarioPreviewError(f"Archive path escapes target: {name!r}")
    if not is_dir and dest == target_root:
        raise ScenarioPreviewError(f"Unsafe file path in archive: {name!r}")
    return dest


def extract_prior_dispatches(
    zip_bytes: bytes,
    output_dir: Path,
    *,
    exclude_dir: str,
    max_keep: int = MAX_PRIOR_DISPATCHES,
    max_files: int = MAX_PRIOR_FILES,
    max_bytes: int = MAX_PRIOR_BYTES,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Safely extract prior ``<run_id>-<attempt>/`` directories and their metadata."""
    output_root = output_dir.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    prior_meta: list[dict[str, Any]] = []
    available_dirs: set[str] = set()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ScenarioPreviewError(f"Unsafe entry in prior artifact: {info.filename!r}")
            posix = PurePosixPath(info.filename)
            if not posix.parts or ".." in posix.parts or posix.is_absolute():
                raise ScenarioPreviewError(f"Unsafe path in prior artifact: {info.filename!r}")
            if (
                posix.parts[0] == "runs.json"
                and len(posix.parts) == 1
                and not info.is_dir()
                and file_type != stat.S_IFDIR
            ):
                if info.file_size > MAX_RUNS_JSON_BYTES:
                    raise ScenarioPreviewError("Prior runs.json exceeds extraction size limit.")
                chunks: list[bytes] = []
                read_total = 0
                with zf.open(info, "r") as src:
                    while chunk := src.read(65536):
                        read_total += len(chunk)
                        if read_total > MAX_RUNS_JSON_BYTES:
                            raise ScenarioPreviewError(
                                "Prior runs.json exceeds extraction size limit."
                            )
                        chunks.append(chunk)
                try:
                    loaded = json.loads(b"".join(chunks).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    loaded = []
                if isinstance(loaded, list):
                    prior_meta = [item for item in loaded if isinstance(item, dict)]
                continue
            top = posix.parts[0]
            if not DISPATCH_DIR_RE.fullmatch(top) or top == exclude_dir:
                continue
            available_dirs.add(top)

        def _sort_key(dirname: str) -> tuple[int, int]:
            rid, att = dirname.split("-", 1)
            return (int(rid), int(att))

        kept = sorted(available_dirs, key=_sort_key, reverse=True)[:max_keep]
        kept_set = set(kept)
        extracted_files = 0
        extracted_bytes = 0
        for info in zf.infolist():
            posix = PurePosixPath(info.filename)
            if not posix.parts or posix.parts[0] not in kept_set:
                continue
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            is_dir = info.is_dir() or file_type == stat.S_IFDIR
            dest = _validate_zip_member(info.filename, output_root, is_dir=is_dir)
            if is_dir:
                dest.mkdir(parents=True, exist_ok=True)
            else:
                extracted_files += 1
                if extracted_files > max_files:
                    raise ScenarioPreviewError("Prior overlay exceeds file count limit.")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, dest.open("wb") as out:
                    while chunk := src.read(65536):
                        extracted_bytes += len(chunk)
                        if extracted_bytes > max_bytes:
                            raise ScenarioPreviewError("Prior overlay exceeds byte size limit.")
                        out.write(chunk)

    by_dir: dict[str, dict[str, Any]] = {}
    for item in prior_meta:
        dirname = item.get("dir")
        rid = str(item.get("run_id") or "")
        att = str(item.get("run_attempt") or "")
        if (
            isinstance(dirname, str)
            and dirname in kept_set
            and POS_INT_RE.fullmatch(rid)
            and POS_INT_RE.fullmatch(att)
            and dirname == f"{rid}-{att}"
            and dirname not in by_dir
        ):
            raw_results = item.get("results")
            results = (
                [row for row in raw_results if isinstance(row, dict)]
                if isinstance(raw_results, list)
                else []
            )
            by_dir[dirname] = {**item, "run_id": rid, "run_attempt": att, "results": results}
    for dirname in kept:
        if dirname not in by_dir:
            rid, att = dirname.split("-", 1)
            by_dir[dirname] = {
                "dir": dirname,
                "run_id": rid,
                "run_attempt": att,
                "scenario_filter": "unknown",
                "created_at": "",
                "run_url": "",
                "results": [],
            }
    return [by_dir[dirname] for dirname in kept], kept


def find_prior_overlay_url(
    repo: str,
    workflow: str,
    artifact_name: str,
    head_sha: str,
    current_run_id: int,
    get_json: Callable[[str], Any],
) -> str | None:
    """Return the download URL of the newest prior unexpired overlay for exact head_sha."""
    encoded_wf = urllib.parse.quote(workflow, safe="")
    encoded_artifact = urllib.parse.quote(artifact_name, safe="")
    runs_url = (
        f"{API}/repos/{repo}/actions/workflows/{encoded_wf}/runs?head_sha={head_sha}&status=success"
    )
    runs = _paginate(get_json, runs_url, "workflow_runs")
    eligible = [
        run
        for run in runs
        if run.get("head_sha") == head_sha
        and run.get("conclusion") == "success"
        and run.get("event") in {"workflow_dispatch", "pull_request"}
        and (run.get("head_repository") or {}).get("full_name") == repo
        and int(run.get("id") or 0) != current_run_id
    ]
    eligible.sort(key=lambda r: (int(r["id"]), int(r.get("run_attempt") or 1)), reverse=True)
    for run in eligible:
        artifacts_url = (
            f"{API}/repos/{repo}/actions/runs/{int(run['id'])}/artifacts?name={encoded_artifact}"
        )
        artifacts = [
            item
            for item in _paginate(get_json, artifacts_url, "artifacts")
            if item.get("name") == artifact_name and item.get("expired") is False
        ]
        artifacts.sort(key=lambda a: int(a.get("id") or 0), reverse=True)
        for item in artifacts:
            url = item.get("archive_download_url")
            if isinstance(url, str) and url.startswith("https://"):
                return url
    return None


def _read_manifest_for_entry(report_dir: Path, manifest_rel: Any) -> dict[str, Any]:
    """Safely read a run manifest referenced by index.json, returning {} if unsafe/missing."""
    if not isinstance(manifest_rel, str) or not manifest_rel:
        return {}
    if "\x00" in manifest_rel or "\\" in manifest_rel:
        return {}
    posix = PurePosixPath(manifest_rel)
    win = PureWindowsPath(manifest_rel)
    if posix.is_absolute() or win.is_absolute() or win.drive or ".." in posix.parts:
        return {}
    root = report_dir.resolve()
    candidate = report_dir / Path(*posix.parts)
    for part in (candidate, *candidate.parents):
        if part == report_dir:
            break
        if part.is_symlink():
            return {}
    resolved = candidate.resolve()
    if root not in resolved.parents or not resolved.is_file():
        return {}
    try:
        loaded = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _format_scenario_label(raw_scenario: Any) -> str:
    if isinstance(raw_scenario, Mapping):
        scenario_id = str(raw_scenario.get("id") or "")
        version = raw_scenario.get("version")
        if scenario_id and version:
            return f"{scenario_id}@{version}"
        return scenario_id
    return str(raw_scenario or "")


def _format_trial_label(raw_trial: Any) -> str:
    if isinstance(raw_trial, Mapping):
        return str(raw_trial.get("name") or "")
    return str(raw_trial or "")


def summarize_report_index(report_dir: Path) -> list[dict[str, str]]:
    """Extract lightweight verdict rows from a Reporter-assembled index.json and run.json."""
    index_path = report_dir / "index.json"
    if not index_path.is_file():
        raise ScenarioPreviewError(f"Assembled report missing index.json: {report_dir}")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    runs = index.get("runs")
    if not isinstance(runs, list):
        raise ScenarioPreviewError("Assembled report index.json missing 'runs' list.")
    rows: list[dict[str, str]] = []
    for item in runs:
        if not isinstance(item, dict):
            continue
        raw_scenario = item.get("scenario")
        raw_trial = item.get("trial")
        manifest: dict[str, Any] = {}
        if raw_scenario is None or raw_trial is None:
            manifest = _read_manifest_for_entry(report_dir, item.get("manifest"))
        if raw_scenario is None:
            raw_scenario = manifest.get("scenario")
        if raw_trial is None:
            raw_trial = manifest.get("trial")
        rows.append(
            {
                "id": str(item.get("id") or manifest.get("id") or ""),
                "trial": _format_trial_label(raw_trial),
                "scenario": _format_scenario_label(raw_scenario),
                "verdict": str(item.get("verdict") or manifest.get("verdict") or "UNKNOWN"),
            }
        )
    return rows


def render_preview_index(
    repo: str,
    head_sha: str,
    dispatches: list[dict[str, Any]],
    *,
    is_default_branch: bool = False,
    pr_number: str = "",
) -> str:
    """Render an accessible static HTML index for all dispatches on one commit."""
    sections = []
    for entry in dispatches:
        dirname = html.escape(str(entry.get("dir") or ""))
        run_id = html.escape(str(entry.get("run_id") or ""))
        attempt = html.escape(str(entry.get("run_attempt") or ""))
        filt = html.escape(str(entry.get("scenario_filter") or "all"))
        created = html.escape(str(entry.get("created_at") or ""))
        run_url = str(entry.get("run_url") or "")
        link_html = (
            f' &middot; <a href="{html.escape(run_url, quote=True)}">workflow run</a>'
            if run_url.startswith(("https://", "http://"))
            else ""
        )
        verdict_items = []
        for row in entry.get("results") or []:
            label = html.escape(str(row.get("scenario") or row.get("trial") or row.get("id") or ""))
            verdict = html.escape(str(row.get("verdict") or "UNKNOWN"))
            verdict_items.append(f"<li><code>{label}</code>: <strong>{verdict}</strong></li>")
        verdicts_html = (
            "<ul>\n" + "\n".join(verdict_items) + "\n</ul>"
            if verdict_items
            else "<p>No runs listed.</p>"
        )
        sections.append(
            f'<section class="dispatch">\n'
            f'  <h2><a href="./{dirname}/">Dispatch {run_id} (attempt {attempt})</a></h2>\n'
            f'  <p class="meta">Filter: <code>{filt}</code> &middot; {created}{link_html}</p>\n'
            f"  {verdicts_html}\n"
            f"</section>"
        )
    body = "\n".join(sections) if sections else "<p>No scenario dispatches recorded yet.</p>"
    escaped_repo = html.escape(repo)
    escaped_sha = html.escape(head_sha[:12])
    back_label = (
        "Back to PR manual preview"
        if not is_default_branch and pr_number and POS_INT_RE.fullmatch(pr_number)
        else "Back to manual"
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Scenario Verification Reports — {escaped_repo}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, sans-serif;
      max-width: 52rem;
      margin: 2.5rem auto;
      padding: 0 1.25rem;
      line-height: 1.55;
      color: #1f2328;
    }}
    h1 {{ font-size: 1.5rem; margin-bottom: 0.25rem; }}
    h2 {{ font-size: 1.125rem; margin: 0 0 0.25rem; }}
    .meta {{ color: #57606a; font-size: 0.9rem; margin: 0 0 0.5rem; }}
    .dispatch {{
      border: 1px solid #d0d7de;
      border-radius: 6px;
      padding: 1rem 1.25rem;
      margin: 1rem 0;
    }}
    ul {{ margin: 0.25rem 0 0; padding-left: 1.25rem; }}
    a {{ color: #0969da; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 0.9em; }}
  </style>
</head>
<body>
  <h1>Go1 Scenario Verification Reports</h1>
  <p class="meta">
    Commit <code>{escaped_sha}</code> &middot; <a href="../">&larr; {back_label}</a>
  </p>
  <p>
    Measured results from manual non-blocking dispatches against the candidate wheel.
    An honest FAIL, UNSUPPORTED, or INCONCLUSIVE verdict with a recorded run is a valid
    result, not a required PR gate.
  </p>
{body}
</body>
</html>
"""


def _md_code_cell(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ").replace("|", "\\|").replace("`", "'")
    return f"`{cleaned}`"


def render_summary(
    *,
    head_sha: str,
    run_id: str,
    run_attempt: str,
    scenario_filter: str,
    results: list[dict[str, str]],
    verify_result: str,
    base_preview_url: str,
    pr_number: str,
    run_url: str,
    is_default_branch: bool = False,
) -> str:
    """Render a Markdown summary for GITHUB_STEP_SUMMARY."""
    dirname = f"{run_id}-{run_attempt}"
    display_filter = scenario_filter.strip() or "all packaged scenarios"
    lines = [
        "### Go1 scenario verification",
        "",
        f"- Commit: `{head_sha}`",
        f"- Scenario filter: {_md_code_cell(display_filter)}",
        f"- Verify matrix result: `{verify_result}`",
        f"- Workflow run: {run_url}",
        "",
    ]
    if is_default_branch:
        base = base_preview_url.rstrip("/")
        index_url = f"{base}/scenarios/"
        lines.extend(
            [
                f"- Main scenario report index (published after this run succeeds): {index_url}",
                f"- This dispatch report: {index_url}{dirname}/",
            ]
        )
        if pr_number and POS_INT_RE.fullmatch(pr_number):
            pr_index_url = f"{base}/pr/{pr_number}/scenarios/"
            lines.append(
                f"- Matching open PR preview index: {pr_index_url} "
                f"(report: {pr_index_url}{dirname}/)"
            )
        lines.append("")
    elif pr_number and POS_INT_RE.fullmatch(pr_number):
        base = base_preview_url.rstrip("/")
        index_url = f"{base}/pr/{pr_number}/scenarios/"
        lines.extend(
            [
                f"- PR preview index (published after this run succeeds): {index_url}",
                f"- This dispatch report: {index_url}{dirname}/",
                "",
            ]
        )
    else:
        baseline_note = (
            "- Preview: none (no open same-repository PR matched this commit, "
            "and this dispatch was not on the default branch). The `pr-preview-reports` "
            "artifact is retained for 14 days on this workflow run."
        )
        lines.extend([baseline_note, ""])
    lines.extend(
        [
            "| Scenario | Trial | Verdict | Run ID |",
            "| --- | --- | --- | --- |",
        ]
    )
    if results:
        for row in results:
            lines.append(
                f"| {_md_code_cell(row['scenario'])} | {_md_code_cell(row['trial'])} | "
                f"{_md_code_cell(row['verdict'])} | {_md_code_cell(row['id'])} |"
            )
    else:
        lines.append("| (none recorded) | — | — | — |")
    verdict_note = (
        "Honest `FAIL`, `UNSUPPORTED`, or `INCONCLUSIVE` verdicts with a recorded run are "
        "valid results and do not fail this workflow. Tooling failures in the verify matrix "
        "fail the run."
    )
    lines.extend(["", verdict_note, ""])
    return "\n".join(lines)


def assemble_preview(
    *,
    repo: str,
    workflow: str,
    artifact_name: str,
    head_sha: str,
    run_id: str,
    run_attempt: str,
    scenario_filter: str,
    report_dir: Path,
    output_dir: Path,
    pr_number: str,
    base_preview_url: str,
    run_url: str,
    verify_result: str,
    is_default_branch: bool = False,
    token: str = "",
    summary_file: Path | None = None,
    get_json: Callable[[str], Any] | None = None,
    get_bytes: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Build a non-colliding preview overlay directory containing this and prior dispatches."""
    if not SHA_RE.fullmatch(head_sha):
        raise ScenarioPreviewError(f"Invalid commit SHA {head_sha!r}.")
    if not POS_INT_RE.fullmatch(run_id) or not POS_INT_RE.fullmatch(run_attempt):
        raise ScenarioPreviewError(f"Invalid run id/attempt: {run_id!r}/{run_attempt!r}.")
    _assert_no_symlinks(report_dir)
    if not (report_dir / "index.html").is_file():
        raise ScenarioPreviewError(f"Assembled report missing index.html: {report_dir}")
    results = summarize_report_index(report_dir)

    dirname = f"{run_id}-{run_attempt}"
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    prior_meta: list[dict[str, Any]] = []
    if (get_json is None or get_bytes is None) and token:
        get_json, get_bytes = make_client(token)
    if get_json is not None and get_bytes is not None:
        try:
            prior_url = find_prior_overlay_url(
                repo, workflow, artifact_name, head_sha, int(run_id), get_json
            )
            if prior_url is not None:
                prior_meta, kept = extract_prior_dispatches(
                    get_bytes(prior_url), output_dir, exclude_dir=dirname
                )
                print(f"Carried forward {len(kept)} prior dispatch(es) for {head_sha[:12]}.")
        except (
            urllib.error.URLError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
            EOFError,
            RuntimeError,
            ValueError,
            ScenarioPreviewError,
            OSError,
        ) as exc:
            print(f"Warning: could not carry forward prior dispatches: {exc}", file=sys.stderr)

    shutil.copytree(report_dir, output_dir / dirname, symlinks=False)
    current = {
        "dir": dirname,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "commit": head_sha,
        "scenario_filter": scenario_filter.strip() or "all",
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_url": run_url,
        "results": results,
    }
    dispatches = [current, *prior_meta]
    dispatches.sort(
        key=lambda item: (int(item.get("run_id") or 0), int(item.get("run_attempt") or 0)),
        reverse=True,
    )
    (output_dir / "runs.json").write_text(json.dumps(dispatches, indent=2) + "\n", encoding="utf-8")
    (output_dir / "index.html").write_text(
        render_preview_index(
            repo,
            head_sha,
            dispatches,
            is_default_branch=is_default_branch,
            pr_number=pr_number,
        ),
        encoding="utf-8",
    )
    if summary_file is not None:
        summary = render_summary(
            head_sha=head_sha,
            run_id=run_id,
            run_attempt=run_attempt,
            scenario_filter=scenario_filter,
            results=results,
            verify_result=verify_result,
            base_preview_url=base_preview_url,
            pr_number=pr_number,
            run_url=run_url,
            is_default_branch=is_default_branch,
        )
        with summary_file.open("a", encoding="utf-8") as handle:
            handle.write(summary)
    return current


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    select_cmd = sub.add_parser("select-scenarios", help="Validate filter and emit scenario list")
    select_cmd.add_argument("--scenario", default="")
    select_cmd.add_argument("--robot", default=ROBOT_NAME)
    select_cmd.add_argument("--github-output", type=Path, default=None)

    write_cmd = sub.add_parser("write-config", help="Export one packaged config to JSON")
    write_cmd.add_argument("--scenario", required=True)
    write_cmd.add_argument("--robot", default=ROBOT_NAME)
    write_cmd.add_argument("--output-dir", type=Path, required=True)

    pr_cmd = sub.add_parser("find-pr", help="Find an open same-repo PR matching head SHA")
    pr_cmd.add_argument("--repo", required=True)
    pr_cmd.add_argument("--head-sha", required=True)
    pr_cmd.add_argument("--github-output", type=Path, default=None)

    merge_cmd = sub.add_parser("merge-results", help="Merge per-scenario runs/ folders")
    merge_cmd.add_argument("--raw-dir", type=Path, required=True)
    merge_cmd.add_argument("--merged-dir", type=Path, required=True)

    preview_cmd = sub.add_parser("assemble-preview", help="Assemble non-colliding preview overlay")
    preview_cmd.add_argument("--repo", required=True)
    preview_cmd.add_argument("--workflow", default="scenarios.yml")
    preview_cmd.add_argument("--artifact", default="pr-preview-reports")
    preview_cmd.add_argument("--head-sha", required=True)
    preview_cmd.add_argument("--run-id", required=True)
    preview_cmd.add_argument("--run-attempt", required=True)
    preview_cmd.add_argument("--scenario-filter", default="")
    preview_cmd.add_argument("--report-dir", type=Path, required=True)
    preview_cmd.add_argument("--output-dir", type=Path, required=True)
    preview_cmd.add_argument("--pr-number", default="")
    preview_cmd.add_argument(
        "--base-preview-url",
        default="https://docs.livingprooflabs.com/livingproof-unitree-go1",
    )
    preview_cmd.add_argument("--run-url", default="")
    preview_cmd.add_argument("--verify-result", default="unknown")
    preview_cmd.add_argument("--is-default-branch", action="store_true")
    preview_cmd.add_argument("--summary-file", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "select-scenarios":
            configs = load_packaged_configs(args.robot)
            selected = select_scenarios(configs, args.scenario)
            _write_github_output(args.github_output, {"scenarios": json.dumps(selected)})
            return 0

        if args.command == "write-config":
            configs = load_packaged_configs(args.robot)
            (scenario_id,) = select_scenarios(configs, args.scenario)
            args.output_dir.mkdir(parents=True, exist_ok=True)
            dest = args.output_dir / f"{scenario_id}.json"
            dest.write_text(json.dumps(configs[scenario_id], indent=2) + "\n", encoding="utf-8")
            print(f"Wrote {dest}")
            return 0

        if args.command == "find-pr":
            token = os.environ.get("GITHUB_TOKEN", "")
            pr_number = ""
            if token:
                try:
                    get_json, _ = make_client(token)
                    found = find_open_pr_number(args.repo, args.head_sha, get_json)
                    if found is not None:
                        pr_number = str(found)
                except (urllib.error.URLError, ScenarioPreviewError, OSError) as exc:
                    print(f"Warning: could not resolve open PR number: {exc}", file=sys.stderr)
            _write_github_output(args.github_output, {"pr_number": pr_number})
            return 0

        if args.command == "merge-results":
            merged = merge_results(args.raw_dir, args.merged_dir)
            print(f"Merged {len(merged)} run(s): {', '.join(merged)}")
            return 0

        if args.command == "assemble-preview":
            token = os.environ.get("GITHUB_TOKEN", "")
            assemble_preview(
                repo=args.repo,
                workflow=args.workflow,
                artifact_name=args.artifact,
                head_sha=args.head_sha,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                scenario_filter=args.scenario_filter,
                report_dir=args.report_dir,
                output_dir=args.output_dir,
                pr_number=args.pr_number,
                base_preview_url=args.base_preview_url,
                run_url=args.run_url,
                verify_result=args.verify_result,
                is_default_branch=args.is_default_branch,
                token=token,
                summary_file=args.summary_file,
            )
            return 0
    except ScenarioPreviewError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
