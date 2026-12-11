# SPDX-License-Identifier: Apache-2.0
"""Pin fetches stay in this package: byte counts and checksums, no simulator helper."""

import io
import json

import pytest

from lpl_go1 import ROOT
from lpl_go1.pins import ChecksumError, fetch, local, sha256


def test_fetch_rejects_a_download_with_the_wrong_checksum(tmp_path):
    """A body of the pinned length with the wrong sha256 is a ChecksumError."""
    body = b"tampered"
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": "0" * 64, "bytes": len(body)}},
            }
        }
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins))
    with pytest.raises(ChecksumError, match="f.txt") as raised:
        fetch(tmp_path, opener=lambda url: io.BytesIO(body))
    assert not isinstance(raised.value, ValueError)
    assert not (tmp_path / "d" / "f.txt").exists()


def test_fetch_rejects_a_pin_missing_bytes_before_any_download(tmp_path):
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": "0" * 64}},
            }
        }
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins))
    called = False

    def opener(url):
        nonlocal called
        called = True
        return io.BytesIO(b"tampered")

    with pytest.raises(ValueError, match="missing bytes"):
        fetch(tmp_path, opener=opener)
    assert called is False
    assert not (tmp_path / "d" / "f.txt").exists()


def test_pin_byte_counts_match_the_downloaded_artifacts():
    groups = json.loads((ROOT / "pins.json").read_text(encoding="utf-8"))["groups"]
    problems = []
    for name, group in groups.items():
        for path, entry in group["files"].items():
            label = f"{name}:{path}"
            recorded = entry.get("bytes")
            if isinstance(recorded, bool) or not isinstance(recorded, int) or recorded < 0:
                problems.append(f"{label}: bytes is {recorded!r}")
                continue
            artifact = local(name, path, ROOT)
            if sha256(artifact) != entry["sha256"]:
                problems.append(f"{label}: cached file is not the pinned artifact")
                continue
            actual = artifact.stat().st_size
            if recorded != actual:
                problems.append(f"{label}: pin {recorded} artifact {actual}")
    assert problems == []
