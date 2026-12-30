# SPDX-License-Identifier: Apache-2.0
"""Build- and test-time fetcher for checksum-pinned upstream Go1 assets.

Downloads missing or mismatched files listed in ``pins.json`` into ``root / group["dest"] / path``
and verifies each file's byte count and SHA-256 digest before moving it into place. Runtime code
under ``src/lpl_go1`` never calls this module or accesses the network; packaging bundles the
verified files into ``lpl_go1/_assets`` via ``hatch_build.py``.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import http.client
import json
import logging
import os
import random
import re
import stat
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# Five attempts. The four waits are 10s, 20s, 40s and 80s, each jittered by 20%
# (about 2-3 minutes altogether). A usable Retry-After replaces that wait, and is
# never longer than MAX_RETRY_AFTER_SECONDS.
MAX_ATTEMPTS = 5
MAX_RETRY_AFTER_SECONDS = 120
DEFAULT_TIMEOUT_SECONDS = 60
_BACKOFF_BASE_SECONDS = 10.0
_BACKOFF_JITTER = 0.2
_RETRY_AFTER_INTEGER = re.compile(r"-?[0-9]+")
_ASCII_DIGITS = re.compile(r"[0-9]+")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


class ChecksumError(RuntimeError):
    pass


class DownloadError(RuntimeError):
    """A pinned file could not be downloaded after every transient attempt."""


class SizeMismatch(Exception):
    """The body length did not match Content-Length or the pin's ``bytes``.

    A short or substituted response is transient and is retried. ``ChecksumError``
    is only for a body of the expected size whose sha256 does not match.
    """

    def __init__(self, label: str, actual: int, expected: list[tuple[str, int]]):
        self.label = label
        self.actual = actual
        self.expected = expected
        counts = " and ".join(f"{count} bytes ({source})" for source, count in expected)
        super().__init__(f"{label}: expected {counts}, downloaded {actual} bytes")


def _default_opener(url: str):
    return urllib.request.urlopen(url, timeout=DEFAULT_TIMEOUT_SECONDS)


def load_pins(root: Path) -> dict:
    return json.loads((Path(root) / "pins.json").read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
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


def _pin_bytes(entry: dict, label: str) -> int:
    """The pin's required ``bytes`` count. A missing field names ``label``."""
    if "bytes" not in entry or entry["bytes"] is None:
        raise ValueError(
            f"{label}: pin is missing bytes. "
            "Each file in pins.json needs a non-negative integer byte count so a short "
            "download is retried instead of accepted as a checksum. "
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


def url_for(group: dict, path: str, entry: dict) -> str:
    url = entry.get("url") or (
        f"https://raw.githubusercontent.com/{group['repository']}/{group['commit']}/{path}"
    )
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError(f"Expected https:// URL for pinned asset {path!r}, got {url!r}")
    return url


def local(group_name: str, path: str, root: Path) -> Path:
    group = load_pins(root)["groups"][group_name]
    return Path(root) / _relative(group["dest"], group_name) / _relative(path, path)


def _ignore_retry_after(url: str, text: str, reason: str) -> None:
    logger.warning(
        "ignoring Retry-After %r for %s (%s); using normal backoff",
        text,
        url,
        reason,
    )


def _retry_after_seconds(url: str, exc: BaseException) -> float | None:
    """Seconds to wait, or None when the header is absent or unusable."""
    headers = getattr(exc, "headers", None)
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    raw = getter("Retry-After")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        _ignore_retry_after(url, text, "missing")
        return None
    if _RETRY_AFTER_INTEGER.fullmatch(text):
        try:
            seconds = int(text)
        except ValueError:
            _ignore_retry_after(url, text, "unparseable")
            return None
        if seconds < 0:
            _ignore_retry_after(url, text, "negative")
            return None
        return float(seconds)
    try:
        when = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        when = None
    if when is None:
        _ignore_retry_after(url, text, "unparseable")
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delay = (when - datetime.now(UTC)).total_seconds()
    if delay < 0:
        _ignore_retry_after(url, text, "negative")
        return None
    return delay


def _backoff_seconds(attempt: int) -> float:
    """Wait after a failed attempt (1-based) before the next try."""
    delay = _BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
    spread = delay * _BACKOFF_JITTER
    return delay + random.uniform(-spread, spread)


def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, SizeMismatch):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        return code == 429 or (isinstance(code, int) and 500 <= code <= 599)
    if isinstance(exc, urllib.error.URLError):
        return True
    return isinstance(exc, (ConnectionError, TimeoutError, http.client.IncompleteRead))


def _close_quietly(obj) -> None:
    close = getattr(obj, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:
        logger.debug("closing download response failed", exc_info=True)


def _http_status(response) -> int | None:
    for name in ("status", "code"):
        value = getattr(response, name, None)
        if isinstance(value, int):
            return value
    return None


def _raise_for_status(url: str, response) -> None:
    status = _http_status(response)
    if status is None or status < 400:
        return
    raise urllib.error.HTTPError(
        url,
        status,
        str(getattr(response, "reason", "") or "HTTP error"),
        getattr(response, "headers", None),
        None,
    )


def _copy_body(response, handle) -> None:
    while True:
        chunk = response.read(1024 * 1024)
        if not chunk:
            return
        handle.write(chunk)


def _content_length(url: str, response) -> int | None:
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    raw = getter("Content-Length")
    if raw is None:
        return None
    text = str(raw).strip()
    if _ASCII_DIGITS.fullmatch(text):
        return int(text)
    logger.warning("ignoring unusable Content-Length %r for %s", raw, url)
    return None


def _size_expectations(
    actual: int, content_length: int | None, pinned_bytes: int | None
) -> list[tuple[str, int]]:
    mismatched: list[tuple[str, int]] = []
    if content_length is not None and actual != content_length:
        mismatched.append(("Content-Length", content_length))
    if pinned_bytes is not None and actual != pinned_bytes:
        mismatched.append(("pin", pinned_bytes))
    return mismatched


def _place_verified(
    url: str,
    dest: Path,
    expected: str,
    label: str,
    opener,
    expected_bytes: int,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            response = opener(url)
            try:
                _raise_for_status(url, response)
                content_length = _content_length(url, response)
                _copy_body(response, handle)
            finally:
                _close_quietly(response)
        actual = tmp.stat().st_size
        if actual == expected_bytes:
            if content_length is not None and content_length != actual:
                logger.warning(
                    "%s: Content-Length says %s bytes but the download is %s bytes, "
                    "which matches the pin; checking sha256",
                    label,
                    content_length,
                    actual,
                )
        else:
            mismatched = _size_expectations(actual, content_length, expected_bytes)
            if mismatched:
                raise SizeMismatch(label, actual, mismatched)
        got = sha256(tmp)
        if got != expected:
            raise ChecksumError(f"{label}: expected {expected}, downloaded {got}")
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _download(
    url: str,
    dest: Path,
    expected: str,
    label: str,
    opener,
    expected_bytes: int,
) -> None:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            _place_verified(url, dest, expected, label, opener, expected_bytes)
            return
        except ChecksumError:
            raise
        except Exception as exc:
            _close_quietly(exc)
            give_up = not _is_transient(exc) or attempt == MAX_ATTEMPTS
            if give_up:
                logger.warning(
                    "download attempt %s/%s failed for %s: %s",
                    attempt,
                    MAX_ATTEMPTS,
                    url,
                    exc,
                )
                if _is_transient(exc):
                    raise DownloadError(
                        f"download of {url} failed after {MAX_ATTEMPTS} attempts: {exc}"
                    ) from exc
                raise
            delay = _retry_after_seconds(url, exc)
            if delay is None:
                delay = _backoff_seconds(attempt)
            elif delay > MAX_RETRY_AFTER_SECONDS:
                logger.warning(
                    "Retry-After for %s is %.0fs, above the %ss cap; waiting %ss",
                    url,
                    delay,
                    MAX_RETRY_AFTER_SECONDS,
                    MAX_RETRY_AFTER_SECONDS,
                )
                delay = float(MAX_RETRY_AFTER_SECONDS)
            logger.warning(
                "download attempt %s/%s failed for %s: %s; retrying in %.1fs",
                attempt,
                MAX_ATTEMPTS,
                url,
                exc,
                delay,
            )
            time.sleep(delay)


def _matches(path: Path, expected_sha256: str, expected_bytes: int) -> bool:
    return (
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size == expected_bytes
        and sha256(path) == expected_sha256
    )


def verify_bundled_tree(root: Path, pins_doc: dict) -> bool:
    """Return True if ``src/lpl_go1/_assets`` holds the exact verified pinned asset set.

    Raises RuntimeError if the path is a symlink (including dangling), non-directory,
    incomplete, tampered, contains intermediate symlinks, or carries unexpected extra files
    so an offline sdist build never silently falls back to the network or ships stale data.
    """
    assets_root = Path(root) / "src" / "lpl_go1" / "_assets"
    if not assets_root.exists() and not assets_root.is_symlink():
        return False
    if assets_root.is_symlink() or not assets_root.is_dir():
        raise RuntimeError(
            f"Staged {assets_root} must be a real directory (not a symlink or file)."
        )
    expected_files: set[Path] = set()
    problems: list[str] = []
    for name, group in pins_doc["groups"].items():
        group_rel = _group_segment(name)
        for path, entry in group["files"].items():
            label = f"{name}:{path}"
            rel = _relative(path, label)
            expected_bytes = _pin_bytes(entry, label)
            expected_sha = _pin_sha256(entry, label)
            full_rel = group_rel / rel
            expected_files.add(full_rel)
            try:
                candidate = _check_components(assets_root, full_rel, directory=False, label=label)
            except ValueError as error:
                problems.append(str(error))
                continue
            if candidate.is_symlink() or not candidate.is_file():
                problems.append(f"{label}: missing staged asset {candidate}")
                continue
            actual_bytes = candidate.stat().st_size
            if actual_bytes != expected_bytes:
                problems.append(f"{label}: expected {expected_bytes} bytes, got {actual_bytes}")
                continue
            actual_sha = sha256(candidate)
            if actual_sha != expected_sha:
                problems.append(f"{label}: expected sha256 {expected_sha}, got {actual_sha}")

    for directory, dirnames, filenames in os.walk(assets_root, followlinks=False):
        current = Path(directory)
        for dirname in list(dirnames):
            sub = current / dirname
            if sub.is_symlink():
                problems.append(f"unexpected symlink directory in staged assets: {sub}")
                dirnames.remove(dirname)
        for filename in filenames:
            entry_path = current / filename
            rel_entry = entry_path.relative_to(assets_root)
            if entry_path.is_symlink() or not stat.S_ISREG(entry_path.lstat().st_mode):
                problems.append(f"unexpected non-regular entry in staged assets: {entry_path}")
            elif rel_entry not in expected_files:
                problems.append(
                    f"unexpected unpinned file in staged assets: {rel_entry.as_posix()}"
                )

    if problems:
        raise RuntimeError(
            "Staged src/lpl_go1/_assets failed verification:\n- " + "\n- ".join(problems)
        )
    return True


def fetch(root: Path, opener=_default_opener) -> list[tuple[str, str, Path]]:
    """Download missing files and verify every pinned file into ``root``.

    Returns ``(group_name, relative_path, local_path)`` entries in manifest order.
    """
    root = Path(root)
    done: list[tuple[str, str, Path]] = []
    for name, group in load_pins(root)["groups"].items():
        group_name = _group_segment(name).as_posix()
        dest_rel = _relative(group["dest"], name)
        dest_root = _check_components(root, dest_rel, directory=True, label=name)
        for path, entry in group["files"].items():
            label = f"{name}:{path}"
            rel = _relative(path, label)
            expected_bytes = _pin_bytes(entry, label)
            expected_sha256 = _pin_sha256(entry, label)
            dest = _check_components(dest_root, rel, directory=False, label=label)
            if not _matches(dest, expected_sha256, expected_bytes):
                _download(
                    url_for(group, path, entry),
                    dest,
                    expected_sha256,
                    label,
                    opener,
                    expected_bytes,
                )
            done.append((group_name, rel.as_posix(), dest))
    return done


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Checkout directory containing pins.json (default: repository root)",
    )
    args = parser.parse_args()
    items = fetch(args.root)
    total_bytes = sum(path.stat().st_size for _, _, path in items)
    print(f"Verified {len(items)} pinned Go1 asset(s) ({total_bytes} bytes) under {args.root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
