# SPDX-License-Identifier: Apache-2.0
"""Unitree Go1 health adapter (#259): entry point, declared items, and Go1 recordings.

Real recordings in tests/data/health (copied unchanged; see PROVENANCE.json there):

- `mujoco-go1-*.mcap` / `gazebo-go1-*.mcap`: the livingproof-health 1.8.0 test fixtures
  (tests/fixtures/observations), three samples each of real Go1 MuJoCo and Gazebo runs.

No full-trial Go1 PASS/FAIL MCAP archive is vendored in this repository, so the fallen,
on-side, non-foot contact, stale, malformed, and real-robot-only cases are synthetic
modifications of those recorded samples and are labelled synthetic below. Full-trial
Go1 MuJoCo execution runs in the repository's `Verify the Go1 robot` CI job.
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

import pytest
from livingproof_health import (
    HealthObservation,
    evaluate_health,
    load_health_adapter,
    replay_health,
)
from livingproof_health.recording import (
    ROBOT_OBSERVATION_TOPIC,
    SIM_OBSERVATION_TOPIC,
    read_mcap,
)
from livingproof_health.snapshots import Replay

from lpl_go1 import BUNDLED_DATA, ROOT
from lpl_go1 import health as health_mod
from lpl_go1.health import _ACTUATOR_TO_JOINT, Go1HealthAdapter, tilt_degrees

DATA = Path(__file__).parent / "data" / "health"
S = 1_000_000_000

REAL_ONLY = (
    "real.battery",
    "real.motor_temperature",
    "real.motor_torque",
    "real.motor_current",
    "real.liveness",
)
IMU_SIGNAL_IDS = ("imu.local_linvel", "imu.gyro", "imu.orientation")
SIM_ITEMS = ("upright", "joint_tracking", "contacts", *IMU_SIGNAL_IDS)


def _sim(path: Path):
    return list(read_mcap(path, topic=SIM_OBSERVATION_TOPIC))


def _robot(path: Path):
    return list(read_mcap(path, topic=ROBOT_OBSERVATION_TOPIC))


def _items(snapshot):
    return snapshot["items"]["health/lpl_go1"]


def _evaluate(snapshot, **kwargs):
    obs = HealthObservation(time_ns=snapshot["time_ns"], snapshot=snapshot, **kwargs)
    return _items(evaluate_health(obs, ["lpl_go1"], include_host_vitals=False))


def _fallen(snapshot, height=0.12, on_side=False):
    out = deepcopy(snapshot)
    pose = out["items"]["base_pose"]
    pose["position"]["z"] = height
    if on_side:
        half = math.sqrt(0.5)
        pose["orientation"] = {"w": half, "x": half, "y": 0.0, "z": 0.0}
    return out


def _pair_dir(tmp_path: Path, simulator: str) -> Path:
    directory = tmp_path / simulator
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "sim-observations.mcap").write_bytes(
        (DATA / f"{simulator}-go1-sim.mcap").read_bytes()
    )
    (directory / "observations.mcap").write_bytes(
        (DATA / f"{simulator}-go1-robot.mcap").read_bytes()
    )
    return directory


# --- registration and declarations ------------------------------------------------------


def test_entry_point_registers_the_go1_adapter():
    lookup = load_health_adapter("lpl_go1")
    assert lookup.found, lookup.reason
    assert isinstance(lookup.adapter, Go1HealthAdapter)
    assert lookup.distribution in ("livingproof-unitree-go1", None)


def test_declared_items_cover_the_required_health_items():
    declared = {item.id: item for item in Go1HealthAdapter().declared_items()}
    assert set(declared) == set(SIM_ITEMS) | set(REAL_ONLY)
    for item_id in REAL_ONLY:
        assert declared[item_id].real_robot_only is True
    for item_id in SIM_ITEMS:
        assert declared[item_id].real_robot_only is False
        assert declared[item_id].stale_after_ns == 100_000_000
    for item_id in ("joint_tracking", "contacts", *IMU_SIGNAL_IDS):
        assert declared[item_id].unit


def test_upright_thresholds_carry_playground_heights_with_sources():
    (upright,) = [i for i in Go1HealthAdapter().declared_items() if i.id == "upright"]
    bounds = {t.name: t for t in upright.thresholds}
    assert set(bounds) == {"nominal_base_height.playground", "fall_base_height.playground"}
    assert bounds["nominal_base_height.playground"].value == 0.278
    assert bounds["fall_base_height.playground"].value == 0.18
    base = BUNDLED_DATA if BUNDLED_DATA.is_dir() else ROOT
    profile = json.loads((base / "configurations" / "playground.json").read_text())
    for name, bound in bounds.items():
        key, configuration = name.split(".")
        assert bound.value == profile["locomotion"][key]["value"]
        assert bound.source and configuration in bound.source and key in bound.source
        assert bound.unit == "m" and bound.comparison == ">="


def test_adapter_reads_bundled_configuration_when_runtime_root_is_unprepared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bundled = tmp_path / "bundled"
    cfg = bundled / "configurations"
    cfg.mkdir(parents=True)
    (cfg / "playground.json").write_bytes(
        (ROOT / "configurations" / "playground.json").read_bytes()
    )
    monkeypatch.setattr(health_mod, "BUNDLED_DATA", bundled)
    monkeypatch.setattr(health_mod, "ROOT", tmp_path / "unprepared-root")
    declared = Go1HealthAdapter().declared_items()
    assert any(item.id == "upright" for item in declared)
    sample = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    assert _evaluate(sample)["upright"]["status"] == "nominal"


# --- upright / posture ------------------------------------------------------------------


@pytest.mark.parametrize("recording", ["mujoco-go1-sim.mcap", "gazebo-go1-sim.mcap"])
def test_upright_on_real_standing_go1_samples(recording):
    for sample in _sim(DATA / recording):
        upright = _evaluate(sample)["upright"]
        assert upright["status"] == "nominal"
        assert upright["value"]["base_height_m"] == pytest.approx(0.278, abs=0.015)
        assert upright["value"]["configuration"] == "playground"
        assert upright["value"]["nominal_base_height_m"] == 0.278
        assert upright["value"]["fall_base_height_m"] == 0.18
        assert upright["value"]["fallen"] is False
        assert upright["value"]["tilt_deg"] < 5
        assert upright["unit"] == "m"
        assert upright["observed_at_ns"] == str(sample["time_ns"])


@pytest.mark.parametrize("recording", ["mujoco-go1-sim.mcap", "gazebo-go1-sim.mcap"])
def test_fallen_synthetic_from_real_samples_is_attention(recording):
    sample = _sim(DATA / recording)[-1]
    items = _evaluate(_fallen(sample))
    assert items["upright"]["status"] == "attention"
    assert items["upright"]["value"]["fallen"] is True
    assert "fallen" in items["upright"]["reason"]
    assert items["contacts"]["status"] == "attention"


def test_on_side_synthetic_reports_tilt_near_90_degrees():
    sample = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    half = math.sqrt(0.5)
    assert tilt_degrees({"w": half, "x": half, "y": 0.0, "z": 0.0}) == pytest.approx(90)
    assert tilt_degrees({"w": 1e200, "x": 1e200, "y": 0.0, "z": 0.0}) == pytest.approx(90)
    upright = _evaluate(_fallen(sample, on_side=True))["upright"]
    assert upright["status"] == "attention"
    assert upright["value"]["tilt_deg"] == pytest.approx(90)


def test_below_nominal_but_above_fall_height_is_reported():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["base_pose"]["position"]["z"] = 0.22
    upright = _evaluate(sample)["upright"]
    assert upright["status"] == "nominal"
    assert upright["value"]["below_nominal_base_height"] is True
    assert upright["value"]["fallen"] is False


def test_unknown_configuration_in_behavior_is_unknown_not_defaulted():
    sample = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    upright = _evaluate(sample, behavior={"configuration": "stock"})["upright"]
    assert upright["status"] == "unknown"


def test_missing_orientation_is_partial_not_nominal():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["base_pose"]["orientation"] = None
    assert _evaluate(sample)["upright"]["status"] == "partial"


def test_missing_base_pose_is_unknown_not_healthy():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["base_pose"] = None
    upright = _evaluate(sample)["upright"]
    assert upright["status"] == "unknown" and upright["value"] is None


def test_no_observation_reports_nothing_as_healthy():
    items = _items(
        evaluate_health(HealthObservation(time_ns=0), ["lpl_go1"], include_host_vitals=False)
    )
    assert items
    assert all(item["status"] in ("not_checked", "unknown") for item in items.values())
    for item_id in REAL_ONLY:
        assert items[item_id]["status"] == "unknown"


# --- joint tracking and sibling recording pairing ---------------------------------------


@pytest.mark.parametrize("simulator", ["mujoco", "gazebo"])
def test_health_fixture_recordings_pair_actuator_targets_to_joint_names(simulator, tmp_path):
    directory = _pair_dir(tmp_path, simulator)
    sim = _sim(directory / "sim-observations.mcap")
    robot = _robot(directory / "observations.mcap")
    assert len(sim) == 3 and len(robot) == 3
    behavior = {"simulator": simulator, "configuration": "playground"}
    out = list(
        replay_health(
            sim,
            ["lpl_go1"],
            observation_dir=directory,
            behavior=behavior,
            include_host_vitals=False,
        )
    )
    assert len(out) == 3
    for snapshot in out:
        items = _items(snapshot)
        assert set(items) == set(SIM_ITEMS) | set(REAL_ONLY)
        for item in items.values():
            assert item["behavior"] == behavior
        for item_id in REAL_ONLY:
            assert items[item_id]["status"] == "unknown"
            assert items[item_id]["real_robot_only"] is True
        assert items["upright"]["status"] == "nominal"
        assert items["contacts"]["status"] == "nominal"
        for item_id in IMU_SIGNAL_IDS:
            assert items[item_id]["status"] == "nominal"
            assert items[item_id]["age_ns"] == "0"
    # Sample 0 (0 ns) pairs tick 1's 12 targets (tick 0 is empty and does not mask it);
    # sample 1 (20 ms) pairs tick 2's 12 targets; sample 2 (40 ms) has no robot sample.
    tracked = [_items(s)["joint_tracking"] for s in out]
    assert tracked[0]["status"] == "nominal"
    assert tracked[1]["status"] == "nominal"
    assert tracked[2]["status"] == "unknown"
    for item in tracked[:2]:
        assert item["unit"] == "rad"
        assert item["value"]["joints_compared"] == 12
        assert item["value"]["joints_missing"] == []
        assert item["value"]["worst_joint"] in _ACTUATOR_TO_JOINT.values()
        assert item["value"]["max_abs_error_rad"] >= 0
    # Without a sibling robot recording, targets are missing: not healthy.
    assert _evaluate(sim[0])["joint_tracking"]["status"] == "unknown"
    # Round trip through the existing livingproof-health/1 reader.
    replay = Replay(out)
    assert Replay.from_json(replay.to_json()).to_json() == replay.to_json()


def test_robot_observation_snapshot_pairs_joints_from_sim_recording(tmp_path):
    directory = _pair_dir(tmp_path, "mujoco")
    robot = _robot(directory / "observations.mcap")
    with_targets = next(r for r in robot if r["items"].get("actuator_targets"))
    tracking = _evaluate(with_targets, observation_dir=directory)["joint_tracking"]
    assert tracking["status"] == "nominal"
    assert tracking["value"]["joints_compared"] == 12
    assert "sim-observations.mcap" in tracking["reason"] or "/sim/observation" in tracking["reason"]


def test_joint_tracking_accepts_direct_joint_names_and_reports_partial():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["actuator_targets"] = {
        "FR_hip_joint": 0.1,
        "FL_hip": -0.1,
        "missing_actuator": 0.0,
    }
    tracking = _evaluate(sample)["joint_tracking"]
    assert tracking["status"] == "partial"
    assert tracking["value"]["joints_compared"] == 2
    assert tracking["value"]["joints_missing"] == ["missing_actuator"]


def test_joint_tracking_flags_duplicate_alias_and_non_string_keys():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["actuator_targets"] = {
        "FR_hip": 1.1,
        "FR_hip_joint": 0.1,
    }
    tracking = _evaluate(sample)["joint_tracking"]
    assert tracking["status"] == "partial"
    assert tracking["value"]["joints_compared"] == 1
    assert tracking["value"]["max_abs_error_rad"] == pytest.approx(1.0)
    assert "duplicate target aliases" in tracking["reason"]

    # Direct adapter call with a non-string key (JSON snapshots reject non-string keys upstream).
    direct = deepcopy(sample)
    direct["items"]["actuator_targets"] = {"FR_hip": 0.1, 123: 0.0}
    results = {
        r.id: r
        for r in Go1HealthAdapter().evaluate(
            HealthObservation(time_ns=direct["time_ns"], snapshot=direct)
        )
    }
    assert results["joint_tracking"].status == "partial"
    assert results["joint_tracking"].value["joints_missing"] == ["123"]


def test_joint_tracking_with_no_matching_joints_is_unknown():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["actuator_targets"] = {"unknown_actuator": 0.5}
    assert _evaluate(sample)["joint_tracking"]["status"] == "unknown"


def test_unreadable_sibling_recording_is_unknown_not_error(tmp_path):
    (tmp_path / "observations.mcap").write_bytes(b"not an mcap file")
    sample = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    assert _evaluate(sample, observation_dir=tmp_path)["joint_tracking"]["status"] == "unknown"


def test_mismatched_clock_skips_sibling_pairing(tmp_path):
    directory = _pair_dir(tmp_path, "mujoco")
    sample = _sim(directory / "sim-observations.mcap")[0]
    tracking = _evaluate(sample, observation_dir=directory, clock="wall-clock")["joint_tracking"]
    assert tracking["status"] == "unknown"


# --- contacts ---------------------------------------------------------------------------


def test_contacts_distinguish_go1_feet_from_non_foot_bodies():
    sample = deepcopy(_sim(DATA / "gazebo-go1-sim.mcap")[0])
    assert _evaluate(sample)["contacts"]["status"] == "nominal"
    sample["items"]["contacts"].append({"geom_a": "", "geom_b": "floor", "depth": 0.001})
    unnamed = _evaluate(sample)["contacts"]
    assert unnamed["status"] == "nominal"
    assert unnamed["value"]["non_foot_floor_contacts"] == []
    sample["items"]["contacts"].append({"geom_a": "trunk", "geom_b": "floor", "depth": 0.01})
    trunk = _evaluate(sample)["contacts"]
    assert trunk["status"] == "attention"
    assert trunk["value"]["non_foot_floor_contacts"] == ["trunk"]


def test_missing_or_partial_contacts_are_not_nominal():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["contacts"] = None
    assert _evaluate(sample)["contacts"]["status"] == "unknown"
    missing_empty = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    missing_empty["items"]["contacts"] = []
    missing_empty["availability"]["contacts"] = "missing"
    assert _evaluate(missing_empty)["contacts"]["status"] == "unknown"
    partial = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    partial["availability"]["contacts"] = "partial"
    assert _evaluate(partial)["contacts"]["status"] == "partial"
    bad_entry = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    bad_entry["items"]["contacts"].append("not-a-mapping")
    assert _evaluate(bad_entry)["contacts"]["status"] == "partial"


# --- IMU freshness ----------------------------------------------------------------------


def test_imu_missing_unavailable_and_malformed_are_not_nominal():
    base = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    no_sensors = deepcopy(base)
    no_sensors["items"]["sensors"] = None
    items = _evaluate(no_sensors)
    for item_id in IMU_SIGNAL_IDS:
        assert items[item_id]["status"] == "unknown"

    mutated = deepcopy(base)
    del mutated["items"]["sensors"]["local_linvel"]
    mutated["items"]["sensors"]["gyro"] = None
    mutated["items"]["sensors"]["orientation"] = [1.0, 0.0]  # wrong length
    items = _evaluate(mutated)
    assert items["imu.local_linvel"]["status"] == "unknown"
    assert items["imu.gyro"]["status"] == "unknown"
    assert items["imu.orientation"]["status"] == "unknown"


# --- real-robot-only items --------------------------------------------------------------


def test_real_robot_only_items_report_valid_readings_and_reject_malformed():
    sample = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    sample["items"]["battery"] = 84.5
    sample["items"]["sensors"]["motor_temperatures"] = [38.0] * 12
    sample["items"]["motor_torques"] = {"FR_hip": 4.2}
    sample["items"]["motor_currents"] = []  # malformed empty list
    sample["items"]["liveness"] = True
    items = _evaluate(sample)
    assert items["real.battery"]["status"] == "nominal"
    assert items["real.battery"]["value"] == 84.5
    assert items["real.motor_temperature"]["status"] == "nominal"
    assert items["real.motor_torque"]["status"] == "nominal"
    assert items["real.motor_current"]["status"] == "unknown"
    assert items["real.liveness"]["status"] == "nominal"
    assert items["real.liveness"]["value"] is True

    # Explicit not-alive liveness is attention, never nominal; bool/str numeric values are rejected.
    unwell = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    unwell["items"]["battery"] = True
    unwell["items"]["motor_torques"] = {"FR_hip": True}
    unwell["items"]["motor_currents"] = "bad"
    unwell["items"]["liveness"] = False
    unwell_items = _evaluate(unwell)
    assert unwell_items["real.battery"]["status"] == "unknown"
    assert unwell_items["real.motor_torque"]["status"] == "unknown"
    assert unwell_items["real.motor_current"]["status"] == "unknown"
    assert unwell_items["real.liveness"]["status"] == "attention"
    assert unwell_items["real.liveness"]["value"] is False

    # Direct adapter call with NaN readings (snapshot() rejects NaN upstream with allow_nan=False).
    nan_sample = deepcopy(sample)
    nan_sample["items"]["sensors"]["motor_temperatures"] = [float("nan")] * 12
    nan_results = {
        r.id: r
        for r in Go1HealthAdapter().evaluate(
            HealthObservation(time_ns=nan_sample["time_ns"], snapshot=nan_sample)
        )
    }
    assert nan_results["real.motor_temperature"].status == "unknown"

    # Mapping-valued liveness reports attention when any topic/node is False.
    partial_live = deepcopy(_sim(DATA / "mujoco-go1-sim.mcap")[0])
    partial_live["items"]["liveness"] = {"lowstate": True, "bms": False}
    live_item = _evaluate(partial_live)["real.liveness"]
    assert live_item["status"] == "attention"
    assert "bms" in live_item["reason"]


# --- advisory, parity, and staleness ----------------------------------------------------


def test_health_is_advisory_and_preserves_recorded_snapshots(tmp_path):
    directory = _pair_dir(tmp_path, "mujoco")
    before = _sim(directory / "sim-observations.mcap")
    after = list(
        replay_health(before, ["lpl_go1"], observation_dir=directory, include_host_vitals=False)
    )
    for original, enriched in zip(before, after):
        for key, value in original.items():
            if key != "items":
                assert enriched[key] == value
        for key, value in original["items"].items():
            assert enriched["items"][key] == value
        assert "verdict" not in enriched["items"]["health/lpl_go1"]
    assert after[-1]["health_adapters"]["advisory"] is True


@pytest.mark.parametrize("simulator", ["mujoco", "gazebo"])
def test_live_and_replay_paths_agree_on_real_recordings(simulator, tmp_path):
    directory = _pair_dir(tmp_path, simulator)
    samples = _sim(directory / "sim-observations.mcap")
    behavior = {"scenario": "straight-walk"}
    out = list(
        replay_health(
            samples,
            ["lpl_go1"],
            observation_dir=directory,
            behavior=behavior,
            include_host_vitals=False,
        )
    )
    for sample, replayed in zip(samples, out):
        live = evaluate_health(
            HealthObservation(
                time_ns=sample["time_ns"],
                snapshot=sample,
                observation_dir=directory,
                behavior=behavior,
                clock=sample["source"]["clock"],
            ),
            ["lpl_go1"],
            include_host_vitals=False,
        )
        assert live == replayed


def test_stale_observation_is_marked_stale():
    sample = _sim(DATA / "mujoco-go1-sim.mcap")[0]
    obs = HealthObservation(time_ns=sample["time_ns"] + S, snapshot=sample)
    items = _items(evaluate_health(obs, ["lpl_go1"], include_host_vitals=False))
    assert items["upright"]["status"] == "stale"
    assert items["contacts"]["status"] == "stale"
    assert items["imu.gyro"]["status"] == "stale"
