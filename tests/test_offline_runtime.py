# SPDX-License-Identifier: Apache-2.0
"""Runtime code under src/lpl_go1 makes no network imports or network calls."""

from __future__ import annotations

import ast
import hashlib
import json
import socket
import subprocess
from pathlib import Path

import numpy as np
import pytest

from lpl_go1 import ROOT, controller
from lpl_go1.pins import verify
from lpl_go1.prepare import main as prepare_main
from lpl_go1.prepare import prepare
from lpl_go1.robot import Go1Robot

FORBIDDEN_NET_MODULES = {
    "urllib",
    "urllib3",
    "http",
    "socket",
    "ssl",
    "ftplib",
    "requests",
    "httpx",
    "aiohttp",
    "subprocess",
    "asyncio",
    "xmlrpc",
    "smtplib",
}
FORBIDDEN_URL_SUBSTRINGS = (
    "raw.githubusercontent.com",
    "https://",
    "http://",
)


def _block_network_and_subprocesses(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args, **kwargs):
        raise AssertionError(f"Unexpected network or subprocess call attempted: {args!r}")

    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)
    monkeypatch.setattr(socket.socket, "connect_ex", fail)
    monkeypatch.setattr(socket.socket, "sendto", fail)
    monkeypatch.setattr(socket.socket, "sendmsg", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)


def test_runtime_package_has_no_network_imports_or_download_urls():
    package = ROOT / "src" / "lpl_go1"
    bundled_assets = package / "_assets"
    offenders: list[str] = []
    for path in sorted(package.rglob("*.py")):
        # Source distributions unpack upstream Playground Python files (with Apache
        # license URLs in comments) under src/lpl_go1/_assets/.
        if bundled_assets in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top in FORBIDDEN_NET_MODULES:
                        offenders.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                if top in FORBIDDEN_NET_MODULES:
                    offenders.append(f"{path.name}: from {node.module}")
        for needle in FORBIDDEN_URL_SUBSTRINGS:
            if needle in text:
                offenders.append(f"{path.name}: contains {needle!r}")
    assert offenders == []


def test_verify_model_and_control_attempt_no_network_calls(monkeypatch):
    _block_network_and_subprocesses(monkeypatch)
    verify(ROOT)
    robot = Go1Robot(ROOT)
    model = robot.model()
    assert Path(model.path).is_file()
    trace = np.load(ROOT / "tests/data/playground-reference-100.npz")
    row = trace["obs"][0]
    default = np.asarray(controller.HOME_POSE)
    down = np.array([0.0, 0.0, -1.0])
    gravity = row[6:9] / np.linalg.norm(row[6:9])
    quat = np.array([1.0 + down @ gravity, *np.cross(down, gravity)])
    quat /= np.linalg.norm(quat)
    sensors = {
        "sensors": {
            "local_linvel": row[0:3].tolist(),
            "gyro": row[3:6].tolist(),
            "orientation": [float(quat[0]), float(-quat[1]), float(-quat[2]), float(-quat[3])],
        },
        "joints": {
            name: {"position": float(pos), "velocity": float(vel)}
            for name, pos, vel in zip(controller.joints(), row[9:21] + default, row[21:33])
        },
    }
    targets = robot.control(sensors, {"velocity_command": [0.2, 0.0, 0.0]})
    assert list(targets) == list(model.actuators)
    assert len(targets) == 12
    assert all(type(value) is float and np.isfinite(value) for value in targets.values())


def test_prepare_materializes_offline_and_leaves_no_partial_profiles_on_bad_assets(
    tmp_path, monkeypatch
):
    _block_network_and_subprocesses(monkeypatch)
    body = b"asset-bytes"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "playground": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/playground",
                "files": {"file.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    pkg = tmp_path / "pkg" / "lpl_go1"
    bundled_data = pkg / "_data"
    bundled_data.mkdir(parents=True)
    (bundled_data / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    (bundled_data / "robot.json").write_text('{"id": "go1"}\n', encoding="utf-8")

    bundled_assets = pkg / "_assets"
    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_DATA", bundled_data)
    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_ASSETS", bundled_assets)

    # Missing _assets must fail before writing any profile JSON into runtime.
    bad_root = tmp_path / "bad-runtime"
    bad_root.mkdir()
    with pytest.raises(FileNotFoundError, match="missing or not a real directory"):
        prepare(bad_root)
    assert not (bad_root / "robot.json").exists()
    assert not (bad_root / "pins.json").exists()

    # Valid _assets materializes offline with zero network calls.
    src = bundled_assets / "playground" / "file.bin"
    src.parent.mkdir(parents=True)
    src.write_bytes(body)
    good_root = tmp_path / "good-runtime"
    good_root.mkdir()
    prepare(good_root)
    assert (good_root / "robot.json").read_text(encoding="utf-8") == '{"id": "go1"}\n'
    assert (good_root / ".cache" / "playground" / "file.bin").read_bytes() == body


def test_prepare_cli_exits_2_on_corrupt_bundled_asset(tmp_path, monkeypatch):
    _block_network_and_subprocesses(monkeypatch)
    body = b"expected"
    digest = hashlib.sha256(body).hexdigest()
    pins_doc = {
        "groups": {
            "playground": {
                "repository": "o/r",
                "commit": "c",
                "dest": ".cache/playground",
                "files": {"file.bin": {"sha256": digest, "bytes": len(body)}},
            }
        }
    }
    pkg = tmp_path / "pkg" / "lpl_go1"
    bundled_data = pkg / "_data"
    bundled_data.mkdir(parents=True)
    (bundled_data / "pins.json").write_text(json.dumps(pins_doc), encoding="utf-8")
    asset = pkg / "_assets" / "playground" / "file.bin"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"corrupt!")

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_DATA", bundled_data)
    monkeypatch.setattr("lpl_go1.prepare.BUNDLED_ASSETS", pkg / "_assets")
    monkeypatch.setattr("lpl_go1.prepare.ROOT", runtime)
    monkeypatch.setattr("sys.argv", ["prepare"])
    with pytest.raises(SystemExit) as exc:
        prepare_main()
    assert exc.value.code == 2


@pytest.mark.parametrize("bad_attr", ["fetch", "url_for", "_download"])
def test_runtime_pins_module_no_longer_exposes_downloader(bad_attr):
    import lpl_go1.pins as pins_mod

    assert not hasattr(pins_mod, bad_attr)
