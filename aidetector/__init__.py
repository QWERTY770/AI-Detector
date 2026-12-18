"""AIDetector — local, multi-source AI-generated image screening workbench."""

from pathlib import Path as _Path
import sys as _sys

# The official CAI c2pa-python wheel and its tiny toml helper are vendored so
# offline C2PA validation works without modifying the machine's Python
# environment. Normal pip installs remain supported via requirements.txt.
_VENDOR_DIR = _Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in _sys.path:
    _sys.path.insert(0, str(_VENDOR_DIR))

__version__ = "1.0.0"
