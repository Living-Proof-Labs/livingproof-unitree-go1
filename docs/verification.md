# Verification and publication

## Build the manual

Use Python 3.11 or newer and Task 3.54.0 on the host. The docs environment is
independent of the simulation environment; it does not install the robot package.

```sh
python3 -m venv .venv-docs
.venv-docs/bin/python -m pip install --require-hashes -r tools/docs/requirements.lock
.venv-docs/bin/python tools/docs/build.py
python3 -m http.server --directory artifacts/docs/html 8000
```

Open `http://localhost:8000/`. The build stages canonical Markdown, generates
Task descriptions with native `task --list --json` and `task --summary` (without
executing task bodies), verifies the pinned brand digest, builds Zensical, and
checks local HTML links/fragments, brand loading, and source identity.
Network access is needed for dependency installation and the immutable brand fetch.

## Evidence and limits

The [Test workflow](https://github.com/Living-Proof-Labs/livingproof-unitree-go1/actions/workflows/test.yml)
runs ruff, the full test suite, and `Verify the Go1 robot` on pull requests and
on main. The verification gate requires the test job and that recorded MuJoCo
run. The robot package does not select a world or a scenario.

The recorded trial is set in `verifier/verifier.json`. It names a scenario and its world (copies under `verifier/catalog`), and uses this repository's own `robot.json` and configuration profile, at 0.5 m/s for the scenario's 27 s limit. The scenario evaluator grades the run alongside Run Integrity, so the run has a scenario and a PASS or FAIL verdict. Only CI reads that config; the package itself still does not select a world or a scenario.

This manual build does not run the robot, verify the README's simulation
commands, or measure software coverage. No pass count or package-release
identity is inferred from documentation CI.

This first documentation baseline preserves the package guide and its anchors.
Task reference is generated. Generated CLI/API references and embedded coverage
reports are deferred explicitly: importing the runtime would require simulation
dependencies and, from a source checkout, staged assets from `tools/fetch_assets.py`
(built wheels bundle those assets offline). Use the existing package guide and the
exact source for now. Full recipe adoption is not claimed. No historical
rendered manuals are maintained; use source tags.

## Publication prerequisites

After review and a separately authorized merge, the Documentation workflow builds
on main and deploys with GitHub Pages. Repository Pages must use **GitHub Actions**,
and the `github-pages` environment must permit only main. An administrator must
confirm any required settings changes; this PR does not change them. No CNAME or
DNS change is needed. Pull requests build a 14-day preview artifact and cannot deploy.

The intended URL is `https://docs.livingprooflabs.com/livingproof-unitree-go1/`.
It returned HTTP 404 during preparation on 2026-11-13; this is not a live-manual claim.
After deployment, record the actual Pages URL and workflow run, match `build.json`
to the deployed source SHA, and verify README navigation, nested page reload,
search/result opening, desktop/mobile/keyboard navigation, and root/source/help/license
links. Update the README and organization directory only after that acceptance.
Independent review and live browser acceptance remain required before declaring
publication complete.

## Versioned reports

Each release publishes the tested Go1 verification run at
[Reports by version](https://docs.livingprooflabs.com/livingproof-unitree-go1/reports/),
with stable per-version links (while retained) at
`/livingproof-unitree-go1/reports/<version>/index.html#run=<uuid>` alongside the
rolling scenario overlay at `/livingproof-unitree-go1/scenarios/`. Earlier
versions are carried forward from the live site using the default retention
limit of 10 versions and the 950 MB site size guard. Pull request preview
deployments, default-branch scenario overlay refreshes, and manual replays
without a `Test` run ID/attempt preserve the published versioned reports
directory without altering release report links.

First versioned release report:
[v4.7.0](https://docs.livingprooflabs.com/livingproof-unitree-go1/reports/4.7.0/index.html)
(published by [Release run 52976098738](https://github.com/Living-Proof-Labs/livingproof-unitree-go1/actions/runs/52976098738)
from [Test run 52975789037](https://github.com/Living-Proof-Labs/livingproof-unitree-go1/actions/runs/52975789037)).
