# SPDX-License-Identifier: Apache-2.0
"""Prepare a writable Go1 data directory offline from bundled checksum-pinned assets.

Files copied through ``tempfile.mkstemp`` start as mode 0600, and replacing the
destination keeps that mode. The job image runs prepare as root and the verifier
as the host user, so the prepared tree is then made readable and traversable by
other users. No network calls are made.
"""

import argparse
import json
import os
import site
import stat
import sysconfig
from pathlib import Path

from lpl_go1 import BUNDLED_ASSETS, BUNDLED_DATA, ROOT, pins


def _check_path(path: Path, *, directory: bool) -> bool:
    """Check the complete path, without following an existing symlink."""
    for component in (*reversed(path.parents), path):
        try:
            mode = component.lstat().st_mode
        except FileNotFoundError:
            return False
        want_directory = component != path or directory
        wanted = stat.S_ISDIR if want_directory else stat.S_ISREG
        if not wanted(mode):
            kind = "directory" if want_directory else "regular file"
            raise ValueError(f"Unsafe Go1 data path: {component} is not a real {kind}")
    return True


def _install_roots() -> set[Path]:
    roots = {
        BUNDLED_DATA.parent.parent,
        Path(sysconfig.get_path("purelib")),
        Path(sysconfig.get_path("platlib")),
        *(Path(path) for path in site.getsitepackages()),
    }
    if user_site := site.getusersitepackages():
        roots.add(Path(user_site))
    return {path.resolve() for path in roots}


def _relative(path: str) -> Path:
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Expected a path within bundled Go1 data: {path}")
    return relative


def _preflight(root: Path) -> list[tuple[Path, bytes]]:
    _check_path(root, directory=True)
    if any(root.resolve().is_relative_to(install) for install in _install_roots()):
        raise ValueError("Go1 data root must be outside installed package directories")

    pending = []
    for source in sorted(BUNDLED_DATA.rglob("*.json")):
        destination = root / source.relative_to(BUNDLED_DATA)
        payload = source.read_bytes()
        if not _check_path(destination, directory=False):
            pending.append((destination, payload))
        elif destination.read_bytes() != payload:
            raise ValueError(
                f"{destination} differs from the installed Go1 profile. "
                "Choose a clean LIVINGPROOF_GO1_DATA_ROOT; no profile was overwritten."
            )

    # Validate all destination paths and bundled asset sources before writing any profiles.
    # Read only the bundled manifest, never a caller-edited copy.
    manifest_path = BUNDLED_DATA / "pins.json"
    manifest = json.loads(manifest_path.read_bytes())
    for group in manifest["groups"].values():
        destination = root / _relative(group["dest"])
        _check_path(destination, directory=True)
        for filename in group["files"]:
            _check_path(destination / _relative(filename), directory=False)
    pins.validate_bundled_assets(BUNDLED_ASSETS, manifest_path)
    return pending


def _share_runtime(root: Path) -> None:
    """Let a user other than the one who prepared ``root`` read it.

    Files gain world read. Directories gain world execute, so they can be
    traversed. A directory that is already world-writable, such as the model
    cache, stays writable.
    """
    root = Path(root)
    if not root.is_dir():
        return
    for directory, _dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(directory)
        mode = current.lstat().st_mode
        if stat.S_ISLNK(mode):
            continue
        current.chmod(mode | 0o755)
        for name in filenames:
            path = current / name
            file_mode = path.lstat().st_mode
            if stat.S_ISREG(file_mode):
                path.chmod(file_mode | 0o644)


def prepare(root: Path = ROOT) -> None:
    if BUNDLED_DATA.is_dir():
        root = root.expanduser().absolute()
        pending = _preflight(root)
        for destination, payload in pending:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output:
                output.write(payload)
        pins.materialize(root, BUNDLED_ASSETS, manifest_path=BUNDLED_DATA / "pins.json")
    else:
        _check_path(Path(root), directory=True)
        pins.verify(root)
    _share_runtime(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        prepare()
    except (OSError, ValueError, KeyError, pins.ChecksumError) as error:
        parser.error(str(error))
    print(f"Go1 assets ready at {ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
