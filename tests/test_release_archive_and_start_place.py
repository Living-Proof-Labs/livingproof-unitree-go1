# SPDX-License-Identifier: Apache-2.0
"""A GitHub release source tarball has no ``.git``.

With hatch-vcs and ``.git_archival.txt`` (export-subst) it still builds the tag's
version, not 0.0.0. The legacy start-place check used the 3.x adapter and the
simulator's vendored worlds, which this package no longer ships.
"""

import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from lpl_go1 import ROOT


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _next_release() -> str:
    tags = _git(ROOT, "tag", "--list", "v[0-9]*").split()
    found = [
        tuple(int(p) for p in m.groups())
        for m in map(re.compile(r"^v(\d+)\.(\d+)\.(\d+)$").match, tags)
        if m
    ]
    major, minor, patch = max(found, default=(0, 0, 0))
    return f"{major}.{minor}.{patch + 1}"


def _wheel_version(source: Path, out: Path) -> str:
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out), str(source)],
        check=True,
        capture_output=True,
        text=True,
    )
    (wheel,) = out.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        (metadata,) = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        text = archive.read(metadata).decode()
    return re.search(r"^Version: (.+)$", text, re.MULTILINE).group(1)


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build the wheel")
def test_release_source_archive_builds_the_tag_version(tmp_path):
    """The committed tree, tagged as the next release, then built like GitHub's tarball.

    The tag goes on a fresh empty commit, so it is the only tag there. Tagging HEAD
    directly would add a second tag when HEAD is already a release (every release
    commit on main), and the archive's ``describe-name`` would name the older tag.
    """
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", "--no-local", str(ROOT), str(clone))
    release = _next_release()
    _git(clone, "commit", "-q", "--allow-empty", "-m", "release candidate")
    _git(clone, "tag", f"v{release}")
    assert _git(clone, "tag", "--points-at", "HEAD").split() == [f"v{release}"]
    archive = tmp_path / "source.tar"
    _git(
        clone,
        "archive",
        "--format=tar",
        f"--prefix=src-{release}/",
        "-o",
        str(archive),
        f"v{release}",
    )
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "archive", filter="data")
    source = tmp_path / "archive" / f"src-{release}"
    assert not (source / ".git").exists()
    if (ROOT / ".cache").is_dir():
        shutil.copytree(ROOT / ".cache", source / ".cache", dirs_exist_ok=True)
        shutil.copytree(ROOT / ".cache", clone / ".cache", dirs_exist_ok=True)
    assert _wheel_version(source, tmp_path / "from-archive") == release
    archival = (source / ".git_archival.txt").read_text()
    assert f"describe-name: v{release}" in archival, archival
    assert _wheel_version(clone, tmp_path / "from-checkout") == release
