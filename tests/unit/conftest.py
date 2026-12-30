"""Opt-in workspaces for tests that need a path suitable for a command hook."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


@pytest.fixture
def hook_workspace():
    # MSIX may place TEMP under a long "#!sandbox..." directory. The exclamation
    # mark is intentionally rejected by production shell-command validation.
    base = Path(__file__).resolve().parents[2] / "build"
    base.mkdir(exist_ok=True)
    if base.resolve() != base:
        pytest.fail("Hook tests require a non-redirected build directory")
    with TemporaryDirectory(prefix="hook-", dir=base) as folder:
        yield Path(folder)
