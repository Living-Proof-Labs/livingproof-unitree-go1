# SPDX-License-Identifier: Apache-2.0
"""Prepare a writable Go1 data directory and fetch the checksum-pinned assets.

Downloads are created with ``tempfile.mkstemp``, which is mode 0600, and replacing
the destination keeps that mode. The job image runs prepare as root and the verifier
as the host user, so the prepared tree is then made readable and traversable by
other users.
"""

import argparse
import json
import os
from pathlib import Path
import site
import stat
import sysconfig

from lpl_go1 import BUNDLED_DATA, ROOT, pins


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

    # Validate all paths the pinned downloader can touch before writing profiles or
    # making any requests. Read only the bundled manifest, never a caller-edited copy.
    manifest = json.loads((BUNDLED_DATA / "pins.json").read_bytes())
    for group in manifest["groups"].values():
        destination = root / _relative(group["dest"])
        _check_path(destination, directory=True)
        for filename in group["files"]:
            _check_path(destination / _relative(filename), directory=False)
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
        if current.is_symlink():
            continue
        current.chmod(current.stat().st_mode | 0o755)
        for name in filenames:
            path = current / name
            if path.is_symlink():
                continue
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode):
                path.chmod(mode | 0o644)


def prepare(root: Path = ROOT) -> None:
    if BUNDLED_DATA.is_dir():
        root = root.expanduser().absolute()
        for destination, payload in _preflight(root):
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output:
                output.write(payload)
    pins.fetch(root)
    _share_runtime(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        prepare()
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Go1 assets ready at {ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
