# SPDX-License-Identifier: Apache-2.0
"""Build-time pin fetching and offline runtime verification/materialization."""

from __future__ import annotations

import hashlib
import io
import json
import sys

import pytest

from lpl_go1 import ROOT
from lpl_go1.pins import ChecksumError, local, materialize, sha256, verify

sys.path.insert(0, str(ROOT / "tools"))
import fetch_assets  # noqa: E402


def test_build_fetcher_rejects_a_download_with_the_wrong_checksum(tmp_path):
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
    (tmp_path / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
    with pytest.raises(fetch_assets.ChecksumError, match="f.txt"):
        fetch_assets.fetch(tmp_path, opener=lambda url: io.BytesIO(body))
    assert not (tmp_path / "d" / "f.txt").exists()


def test_build_fetcher_rejects_a_pin_missing_bytes_before_any_download(tmp_path):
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
    (tmp_path / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
    called = False

    def opener(url):
        nonlocal called
        called = True
        return io.BytesIO(b"tampered")

    with pytest.raises(ValueError, match="missing bytes"):
        fetch_assets.fetch(tmp_path, opener=opener)
    assert called is False
    assert not (tmp_path / "d" / "f.txt").exists()


def test_materialize_copies_verified_bundled_assets_and_reuses_valid_dest(tmp_path):
    body = b"verified-asset"
    digest = hashlib.sha256(body).hexdigest()
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"sub/f.txt": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    manifest = tmp_path / "pins.json"
    manifest.write_text(json.dumps(pins), encoding="utf-8")
    assets = tmp_path / "assets"
    src = assets / "g" / "sub" / "f.txt"
    src.parent.mkdir(parents=True)
    src.write_bytes(body)

    runtime = tmp_path / "runtime"
    out = materialize(runtime, assets, manifest_path=manifest)
    dest = runtime / "d" / "sub" / "f.txt"
    assert out == [dest]
    assert dest.read_bytes() == body

    # Removing the bundled source still succeeds when the destination matches the pin.
    src.unlink()
    assert materialize(runtime, assets, manifest_path=manifest) == [dest]


def test_materialize_rejects_corrupt_or_missing_or_symlink_bundled_asset(tmp_path):
    body = b"gooddata"
    digest = hashlib.sha256(body).hexdigest()
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    manifest = tmp_path / "pins.json"
    manifest.write_text(json.dumps(pins), encoding="utf-8")
    assets = tmp_path / "assets"
    runtime = tmp_path / "runtime"

    with pytest.raises(FileNotFoundError, match="missing or not a regular file"):
        materialize(runtime, assets, manifest_path=manifest)

    src = assets / "g" / "f.txt"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"baddata!")
    with pytest.raises(ChecksumError, match="f.txt"):
        materialize(runtime, assets, manifest_path=manifest)
    assert not (runtime / "d" / "f.txt").exists()

    src.write_bytes(b"short")
    with pytest.raises(ChecksumError, match="expected 8 bytes"):
        materialize(runtime, assets, manifest_path=manifest)

    real = tmp_path / "real.txt"
    real.write_bytes(body)
    src.unlink()
    src.symlink_to(real)
    with pytest.raises(ValueError, match="unsafe path"):
        materialize(runtime, assets, manifest_path=manifest)


def test_verify_rejects_missing_or_tampered_staged_assets(tmp_path):
    body = b"ok-bytes"
    digest = hashlib.sha256(body).hexdigest()
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="tools/fetch_assets.py"):
        verify(tmp_path)

    dest = tmp_path / "d" / "f.txt"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"tampered")
    with pytest.raises(ChecksumError, match="f.txt"):
        verify(tmp_path)

    dest.write_bytes(body)
    assert verify(tmp_path) == [dest]


def test_verify_bundled_tree_rejects_incomplete_symlinks_and_extra_files(tmp_path):
    body = b"ok"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    assets_root = tmp_path / "src" / "lpl_go1" / "_assets"
    assets_root.parent.mkdir(parents=True)

    # Dangling symlink must fail instead of returning False (silent network fallback).
    assets_root.symlink_to(tmp_path / "nonexistent")
    with pytest.raises(RuntimeError, match="must be a real directory"):
        fetch_assets.verify_bundled_tree(tmp_path, pins_doc)
    assets_root.unlink()

    # Intermediate symlinked group directory must fail.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_bytes(body)
    assets_root.mkdir()
    (assets_root / "g").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="failed verification"):
        fetch_assets.verify_bundled_tree(tmp_path, pins_doc)
    (assets_root / "g").unlink()

    # Wrong bytes fail, valid file passes, extra unpinned file fails.
    group_dir = assets_root / "g"
    group_dir.mkdir(parents=True)
    (group_dir / "f.txt").write_bytes(b"no")
    with pytest.raises(RuntimeError, match="failed verification"):
        fetch_assets.verify_bundled_tree(tmp_path, pins_doc)

    (group_dir / "f.txt").write_bytes(body)
    assert fetch_assets.verify_bundled_tree(tmp_path, pins_doc) is True

    (group_dir / "extra.txt").write_bytes(b"stale")
    with pytest.raises(RuntimeError, match="unexpected unpinned file"):
        fetch_assets.verify_bundled_tree(tmp_path, pins_doc)


def test_intermediate_symlink_and_group_name_guards(tmp_path):
    body = b"ok"
    digest = hashlib.sha256(body).hexdigest()
    bad_group_manifest = tmp_path / "bad_group.json"
    bad_group_manifest.write_text(
        json.dumps(
            {
                "groups": {
                    "a/b": {
                        "repository": "o/r",
                        "commit": "c",
                        "dest": "d",
                        "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="single path segment"):
        materialize(tmp_path / "r", tmp_path / "a", manifest_path=bad_group_manifest)

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_bytes(body)
    good_manifest = tmp_path / "pins.json"
    good_manifest.write_text(
        json.dumps(
            {
                "groups": {
                    "g": {
                        "repository": "o/r",
                        "commit": "c",
                        "dest": "d",
                        "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    symlink_runtime = tmp_path / "sym-runtime"
    symlink_runtime.mkdir()
    (symlink_runtime / "d").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="unsafe path"):
        verify(symlink_runtime, manifest_path=good_manifest)
    with pytest.raises(ValueError, match="unsafe path"):
        materialize(symlink_runtime, tmp_path / "assets", manifest_path=good_manifest)

    symlink_assets = tmp_path / "sym-assets"
    symlink_assets.mkdir()
    (symlink_assets / "g").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="unsafe path"):
        materialize(tmp_path / "clean-runtime", symlink_assets, manifest_path=good_manifest)


def test_build_fetcher_retries_size_mismatch_and_enforces_https(tmp_path, monkeypatch):
    body = b"goodbody"
    digest = hashlib.sha256(body).hexdigest()
    pins = {
        "groups": {
            "g": {
                "repository": "o/r",
                "commit": "c",
                "dest": "d",
                "files": {"f.txt": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
    responses = [io.BytesIO(b"short"), io.BytesIO(body)]
    monkeypatch.setattr(fetch_assets.time, "sleep", lambda _s: None)
    items = fetch_assets.fetch(tmp_path, opener=lambda _url: responses.pop(0))
    assert len(items) == 1
    assert (tmp_path / "d" / "f.txt").read_bytes() == body
    assert not list((tmp_path / "d").glob("*.part"))

    with pytest.raises(ValueError, match="https://"):
        fetch_assets.url_for({"repository": "o/r", "commit": "c"}, "f.txt", {"url": "http://x/f"})

    class _Exc:
        headers = {"Retry-After": "9" * 5000}

    assert fetch_assets._retry_after_seconds("https://example.invalid", _Exc()) is None


def test_pin_byte_counts_match_the_staged_artifacts():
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
                problems.append(f"{label}: staged file is not the pinned artifact")
                continue
            actual = artifact.stat().st_size
            if recorded != actual:
                problems.append(f"{label}: pin {recorded} artifact {actual}")
    assert problems == []
