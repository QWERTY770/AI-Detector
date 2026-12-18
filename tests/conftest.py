from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The real app uses the native Windows platform. Tests render offscreen with
# the system fonts explicitly loaded, so no window pops up on the user's desktop.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"))
os.environ.setdefault("NO_COLOR", "1")

from aidetector.config import load_settings  # noqa: E402
from aidetector.orchestrator import scan_image  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture
def tmp_path():
    """A workspace-local disposable path.

    Pytest's built-in tmp_path goes through user Temp and its permission
    hardening does not agree with the DSH Windows sandbox. Tests only need
    short-lived output folders, so create them directly under the workspace.
    """
    path = ROOT / "_test_tmp" / uuid.uuid4().hex[:12]
    path.mkdir(parents=True, exist_ok=False)
    return path


@pytest.fixture
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def offline_report():
    return scan_image(str(FIXTURES / "generated" / "flux2_pro.jpg"), load_settings(), mode="offline")


@pytest.fixture(scope="session")
def qapp():
    pytest.importorskip("PyQt5")
    from aidetector import gui as gui_module
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(gui_module.build_stylesheet())
    yield app
