# Unitree Go1

This package connects a pinned Unitree Go1 model and MuJoCo Playground walking
policy to Living Proof Labs simulation. The `go1` provider owns the model, the
policy and the asset pins. It does not select a world or a scenario, and it
does not import a simulator. Start with the
[existing package guide](../README.md) for configuration, setup commands,
and limitations.

Only `playground` is offered. This is a robot package, not a hardware safety
claim. The repository's Test workflow selects and records its MuJoCo trial.

- [Guides: package setup and behavior](../README.md)
- [Verification and manual preview](verification.md)
- [Contribute, help, and licensing](contribute.md)
- [Documentation home and related manuals](https://docs.livingprooflabs.com/)

The repository owns this manual. Upstream policies, schemas, simulation execution,
and grading remain with their respective projects linked from the package guide.
