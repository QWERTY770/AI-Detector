"""AIDetector — local, multi-source AI-generated image screening workbench."""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _package_version
from pathlib import Path as _Path
import sys as _sys

# The official CAI c2pa-python wheel and its tiny toml helper are vendored so
# offline C2PA validation works without modifying the machine's Python
# environment. Dependencies and the distribution version are declared in
# pyproject.toml; normal editable installs keep this vendor directory in reach.
_VENDOR_DIR = _Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in _sys.path:
    _sys.path.insert(0, str(_VENDOR_DIR))

try:
    __version__ = _package_version("aidetector")
except _PackageNotFoundError:
    # Running from a source checkout before `pip install -e .`.
    __version__ = "1.0.1"
