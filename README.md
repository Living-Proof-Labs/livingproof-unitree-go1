# livingproof-unitree-go1

**Start here: documentation** — [manual source and preview instructions](docs/index.md).
The rendered manual is awaiting publication and live verification.

Living Proof Labs robot package: Unitree Go1 quadruped. It pins an official model and a published, ready-made walking controller, and registers that controller as the `go1` robot for `livingproof_robot.load_robot("go1")`.

This package does not select a world or a scenario, and it does not import a simulator. Physics and world translation stay with the simulator that loads the robot by name. `Robot verification gate` requires the test suite and a recorded MuJoCo run of that robot.

Living Proof Labs does not train or tune controllers. A robot is validated only with a walking controller or policy its maker or a maintained project has already published.

## What is here

| File | Purpose |
|---|---|
| `robot.json` | Robot profile (robot-capability-specs v2.3.0): quadruped, width 0.282 m and length 0.679 m measured from the mesh vertices, one configuration, MuJoCo |
| `manifest.json` | Robot manifest (`livingproof-robot-manifest/0.1`, robot-capability-specs v2.3.0). It cites the profile, the configuration and every pinned asset, and lists the scenario ids this package declares. Its `adapter` field names `lpl_go1.robot:make_robot`. The package does not register a `[tool.livingproof]` adapter |
| `configurations/playground.json` | MuJoCo Playground `go1_policy.onnx`, on Playground's own Go1 MJCF and `<position>` actuators (kp 35, joint damping 0.5) |
| `pins.json` | Upstream model, policy and schema files by repository, commit and sha256, including the robot-manifest schema at v2.3.0. Nothing is vendored. No world and no scenario file |
| `runner.json` | Runner settings that are not part of a specification, all marked `chosen`: the sample rate and the stand length. There is no seed and no noise |
| `src/lpl_go1/` | The `go1` provider: model description, policy and asset pins. Importing it loads no simulator |
| `pyproject.toml` | Depends on `livingproof-robot`, numpy and onnxruntime. It does not depend on `livingproof-sim-mujoco`. `uv.lock` records the registry builds |
| `.github/workflows/test.yml` | Runs ruff and the full test suite on pull requests and on main, on ubuntu-24.04 and ubuntu-24.04-arm, then records one MuJoCo run of `go1` |

**One configuration.** Unitree publishes no Go1 locomotion policy. unitree_rl_gym (276801e) ships G1, H1 and H1-2 policies only; unitree_rl_lab and unitree_rl_mjlab ship G1 only; unitree_mujoco ships none; unitree_guide is a model-based ROS controller, not a policy artifact. So `stock` is not offered. The only configuration is `playground`.

**Source of truth.** The observation and action layout comes from Playground's `play_go1_joystick.py` and the Go1 `joystick.py` env at 12ad7f3:

- Observation: local linvel, gyro, gravity in the IMU frame, q - home, dq, last action, command. There is no gait phase, and the command comes last.
- Action: position target = home + 0.5 * action. The provider acts on every `control` call (`control_dt_s` 0.02). The simulator owns the physics step. Playground's own loop used a first tick of 4 and five steps of 0.004 s; that loop is not this package.

The test suite keeps a 100-tick regression of `control` against a committed reference trace.

**Provider.** `livingproof_robot.load_robot("go1")` returns `lpl_go1.robot.Go1Robot`, a `Robot` and a `ControllableRobot`. `model()` writes an MJCF under the prepared runtime from the pinned robot file, adding five horizontal rangefinders on `trunk` (`range_front`, `range_front_left`, `range_front_right`, `range_left`, `range_right`) and the `home` keyframe. `control(sensors, command)` applies symmetric local rangefinder steering when walking forward with zero commanded yaw rate (passing commands through unchanged when rangefinder readings are absent, in open space, when `vx <= 0`, or when an explicit yaw rate is commanded) and returns 12 position targets keyed by actuator name. `command["velocity_command"]` is `[vx, vy, yaw rate]` and defaults to zero. Importing `lpl_go1.robot` loads no `mujoco`, `torch`, `livingproof_sim` or `livingproof_sim_mujoco`.

**Model files.** The menagerie meshes are fetched to `.cache/playground/mujoco_playground/mujoco_menagerie`, the directory `go1_mjx_feetonly.xml` names with its relative mesh paths, so a simulator that loads the robot file by path can compile it. This package does not compile the model and does not add a world.

## Tasks

```
uv sync && uv run pytest tests          # uv sync + tests (the session fetches and verifies every pin)
uv run ruff check . && uv run ruff format --check .
uv run pytest tests
task prepare                            # fetch pinned assets into the writable runtime
```

`task prepare` runs `python -m lpl_go1.prepare`.

## Prepare an installed package

A wheel includes the same robot, configuration, pin manifest and runner settings
as the checkout. Before using an installed provider, prepare its writable runtime
directory and fetch the original pinned upstream assets:

```sh
python -m lpl_go1.prepare
```

Preparation uses a version-specific directory below `$XDG_CACHE_HOME` (or
`~/.cache`). To choose a different location, set `LIVINGPROOF_GO1_DATA_ROOT` before
both preparation and use. Use a real directory outside Python's installation
directories. Preparation rejects symlinks on its destination paths, reuses verified
downloads, and refuses to overwrite profiles that differ from the package. Importing the provider does
not download files or write to its installation.

Official verification uses the recorded MuJoCo run in this repository's Test workflow.
An installed data directory is not a Git checkout.

## Verification

`test.yml` runs ruff, the provider tests, and `Verify the Go1 robot`. The gate requires the test job and that recorded run. A verdict is not the gate. The robot package does not select the world used for the run, and it does not change the shared livingproof image.

## Rules

- No generated files are committed: no downloaded models or policies, no run output.
- Upstream licenses are honoured. The Playground MJCF and policy are Apache-2.0. The menagerie Go1 meshes are BSD-3-Clause (Unitree Robotics). This repository's own code is Apache-2.0.
