# SPDX-License-Identifier: Apache-2.0
"""Prepare a writable Go1 data directory and fetch the checksum-pinned assets."""

import argparse
from pathlib import Path

from livingproof_sim_mujoco import pins

from lpl_go1 import BUNDLED_DATA, ROOT


def prepare(root: Path = ROOT) -> None:
    if BUNDLED_DATA.is_dir():
        for source in sorted(BUNDLED_DATA.rglob("*.json")):
            destination = root / source.relative_to(BUNDLED_DATA)
            payload = source.read_bytes()
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                with destination.open("xb") as output:
                    output.write(payload)
            except FileExistsError:
                if destination.read_bytes() != payload:
                    raise ValueError(
                        f"{destination} differs from the installed Go1 profile. "
                        "Choose a clean LIVINGPROOF_GO1_DATA_ROOT; no profile was overwritten."
                    ) from None
    pins.fetch(root)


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
