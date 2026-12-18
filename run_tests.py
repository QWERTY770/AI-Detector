"""Run the test suite in this checkout.

On a restricted Windows sandbox, pytest's optional colorama probe can hit a
file-permission error unrelated to AIDetector. A tiny no-op stub lets the tests
run there; on a normal terminal colorama is left untouched.
"""
from __future__ import annotations

import os
import sys
import types

os.environ.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

try:
    import colorama  # noqa: F401
except (ImportError, PermissionError):
    sys.modules.setdefault("colorama", types.ModuleType("colorama"))

import pytest

raise SystemExit(pytest.main(sys.argv[1:] or ["-q", "--disable-warnings", "-p", "no:cacheprovider"]))

