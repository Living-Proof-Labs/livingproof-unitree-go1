# SPDX-License-Identifier: Apache-2.0
import pytest

from lpl_go1 import ROOT
from lpl_go1.pins import verify


@pytest.fixture(scope="session", autouse=True)
def pinned_files():
    """Tests run offline against staged pinned upstream files, verified by sha256."""
    verify(ROOT)
