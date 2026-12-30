# SPDX-License-Identifier: Apache-2.0
# Recovered from Living-Proof-Labs/livingproof-sim-mujoco@124a0306e3acf1a30be2ac17a624f43eb6c931b3
# (src/livingproof_sim_mujoco/pins.py). HTTP downloading moved to tools/fetch_assets.py so
# runtime code under src/lpl_go1 never accesses the network.
"""Offline verification and materialization for checksum-pinned Go1 assets.

A robot package keeps a ``pins.json`` (groups of files with a sha256, a required
``bytes`` length, and a ``dest`` directory). Build-time packaging (``hatch_build.py``
and ``tools/fetch_assets.py``) downloads and verifies upstream files into the wheel.
At runtime, ``materialize(root, assets_dir)`` copies missing or mismatched files from
the bundled directory into ``root`` after verifying byte counts and sha256, and
``verify(root)`` checks files already staged in a source checkout. Neither performs
any network call.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

_CHUNK_BYTES = 1024 * 1024
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class ChecksumError(RuntimeError):
    """A pinned file did not match its expected byte count or sha256 digest."""


def load_pins(root: Path, manifest_path: Path | None = None) -> dict:
    target = Path(manifest_path) if manifest_path is not None else Path(root) / "pins.json"
    return json.loads(target.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: str, label: str) -> Path:
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"{label}: expected a safe relative path, got {path!r}")
    return relative


def _group_segment(name: str) -> Path:
    rel = _relative(name, name)
    if len(rel.parts) != 1 or name in {".", ".."}:
        raise ValueError(f"{name!r}: group name must be a single path segment")
    return rel


def _check_components(base: Path, rel: Path, *, directory: bool, label: str) -> Path:
    """Walk every component from ``base`` through ``rel`` with lstat; refuse symlinks."""
    if base.is_symlink() or (base.exists() and not base.is_dir()):
        raise ValueError(f"{label}: unsafe base path {base} is not a real directory")
    current = base
    for index, part in enumerate(rel.parts):
        current = current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            return base / rel
        is_last = index == len(rel.parts) - 1
        want_dir = directory or not is_last
        wanted = stat.S_ISDIR if want_dir else stat.S_ISREG
        if not wanted(mode):
            kind = "directory" if want_dir else "regular file"
            raise ValueError(f"{label}: unsafe path {current} is not a real {kind}")
    return current


def local(group_name: str, path: str, root: Path, manifest_path: Path | None = None) -> Path:
    group = load_pins(root, manifest_path=manifest_path)["groups"][group_name]
    return Path(root) / _relative(group["dest"], group_name) / _relative(path, path)


def _pin_bytes(entry: dict, label: str) -> int:
    """The pin's required ``bytes`` count. A missing field names ``label``."""
    if "bytes" not in entry or entry["bytes"] is None:
        raise ValueError(
            f"{label}: pin is missing bytes. "
            "Each file in pins.json needs a non-negative integer byte count. "
            'Example: "go1_policy.onnx": {"sha256": "<64 hex>", "bytes": 772916}'
        )
    value = entry["bytes"]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: pin bytes must be a non-negative integer, got {value!r}")
    return value


def _pin_sha256(entry: dict, label: str) -> str:
    value = entry.get("sha256")
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError(f"{label}: pin sha256 must be 64 lowercase hex chars, got {value!r}")
    return value


def _matches(path: Path, expected_sha256: str, expected_bytes: int) -> bool:
    return (
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size == expected_bytes
        and sha256(path) == expected_sha256
    )


def _copy_verified(
    source: Path,
    dest: Path,
    expected_sha256: str,
    expected_bytes: int,
    label: str,
) -> None:
    """Stream ``source`` to a temp file beside ``dest``, verify size and sha256, then replace."""
    if source.is_symlink() or not source.is_file():
        raise FileNotFoundError(
            f"{label}: bundled Go1 asset is missing or not a regular file: {source}"
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
    tmp = Path(name)
    digest = hashlib.sha256()
    actual = 0
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as incoming:
            while chunk := incoming.read(_CHUNK_BYTES):
                actual += len(chunk)
                if actual > expected_bytes:
                    raise ChecksumError(
                        f"{label}: expected {expected_bytes} bytes, "
                        f"bundled asset exceeds {expected_bytes} bytes"
                    )
                output.write(chunk)
                digest.update(chunk)
        if actual != expected_bytes:
            raise ChecksumError(
                f"{label}: expected {expected_bytes} bytes, bundled asset has {actual} bytes"
            )
        got = digest.hexdigest()
        if got != expected_sha256:
            raise ChecksumError(f"{label}: expected {expected_sha256}, bundled asset has {got}")
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def validate_bundled_assets(assets_dir: Path, manifest_path: Path) -> None:
    """Ensure ``assets_dir`` exists and every pinned source path is a real regular file."""
    assets_dir = Path(assets_dir)
    if assets_dir.is_symlink() or not assets_dir.is_dir():
        raise FileNotFoundError(
            f"Bundled Go1 assets directory is missing or not a real directory: {assets_dir}"
        )
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    for name, group in manifest["groups"].items():
        group_rel = _group_segment(name)
        for path in group["files"]:
            label = f"{name}:{path}"
            rel = _relative(path, label)
            source = _check_components(assets_dir, group_rel / rel, directory=False, label=label)
            if source.is_symlink() or not source.is_file():
                raise FileNotFoundError(
                    f"{label}: bundled Go1 asset is missing or not a regular file: {source}"
                )


def materialize(root: Path, assets_dir: Path, manifest_path: Path | None = None) -> list[Path]:
    """Ensure every pinned file exists in ``root`` by copying from ``assets_dir`` offline.

    Already-present files matching both ``bytes`` and ``sha256`` are reused. Missing or
    mismatched destinations are replaced atomically after verifying the bundled source.
    Raises ``FileNotFoundError``, ``ChecksumError``, or ``ValueError`` on failure.
    """
    root = Path(root)
    assets_dir = Path(assets_dir)
    done: list[Path] = []
    for name, group in load_pins(root, manifest_path=manifest_path)["groups"].items():
        group_rel = _group_segment(name)
        dest_rel = _relative(group["dest"], name)
        dest_root = _check_components(root, dest_rel, directory=True, label=name)
        for path, entry in group["files"].items():
            label = f"{name}:{path}"
            rel = _relative(path, label)
            expected_bytes = _pin_bytes(entry, label)
            expected_sha256 = _pin_sha256(entry, label)
            dest = _check_components(dest_root, rel, directory=False, label=label)
            if not _matches(dest, expected_sha256, expected_bytes):
                source = _check_components(
                    assets_dir, group_rel / rel, directory=False, label=label
                )
                _copy_verified(source, dest, expected_sha256, expected_bytes, label)
            done.append(dest)
    return done


def verify(root: Path, manifest_path: Path | None = None) -> list[Path]:
    """Verify every pinned file already exists under ``root`` with zero network access."""
    root = Path(root)
    done: list[Path] = []
    for name, group in load_pins(root, manifest_path=manifest_path)["groups"].items():
        dest_rel = _relative(group["dest"], name)
        dest_root = _check_components(root, dest_rel, directory=True, label=name)
        for path, entry in group["files"].items():
            label = f"{name}:{path}"
            rel = _relative(path, label)
            expected_bytes = _pin_bytes(entry, label)
            expected_sha256 = _pin_sha256(entry, label)
            dest = _check_components(dest_root, rel, directory=False, label=label)
            if dest.is_symlink() or not dest.is_file():
                raise FileNotFoundError(
                    f"{label}: missing staged asset {dest}. "
                    "Run `uv run python tools/fetch_assets.py` from a checkout to fetch "
                    "build-time assets before running tests or prepare."
                )
            actual = dest.stat().st_size
            if actual != expected_bytes:
                raise ChecksumError(
                    f"{label}: expected {expected_bytes} bytes, found {actual} bytes at {dest}"
                )
            got = sha256(dest)
            if got != expected_sha256:
                raise ChecksumError(f"{label}: expected {expected_sha256}, found {got} at {dest}")
            done.append(dest)
    return done
