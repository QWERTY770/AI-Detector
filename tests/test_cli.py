from __future__ import annotations

import json
import os
import subprocess
import sys

from .conftest import ROOT

GENERATED = str(ROOT / "tests" / "fixtures" / "generated" / "flux2_pro.jpg")


def _run(*args):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "aidetector", *args],
        cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
    )


def test_cli_help_and_version():
    help_result = _run("--help")
    assert help_result.returncode == 0
    assert "scan" in help_result.stdout and "doctor" in help_result.stdout
    version = _run("--version")
    assert version.returncode == 0 and "1.0.0" in version.stdout


def test_cli_offline_scan_writes_report_and_partial_is_not_fatal(tmp_path):
    out = tmp_path / "result.json"
    result = _run("scan", GENERATED, "--mode", "offline", "--out", str(out), "--no-html")
    assert result.returncode == 0, result.stderr
    assert out.exists() and not out.with_suffix(".html").exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["tool"]["mode"] == "offline"
    assert data["partial"] is False
    assert data["assessment"]["ai_probability"] > 0.85
    assert "高度疑似 AI 生成" in result.stdout
    assert "未启用" in result.stdout


def test_cli_missing_image_is_input_error_no_traceback(tmp_path):
    result = _run("scan", str(tmp_path / "missing.jpg"), "--mode", "offline", "--no-save")
    assert result.returncode == 2
    assert "错误 [file_not_found]" in result.stderr
    assert "Traceback" not in result.stderr
    assert "Traceback" not in result.stdout


def test_cli_quiet_scan_no_progress_lines(tmp_path):
    out = tmp_path / "quiet.json"
    result = _run("scan", GENERATED, "--mode", "offline", "--out", str(out), "--no-html", "--quiet")
    assert result.returncode == 0, result.stderr
    assert "[1/3]" not in result.stdout
    assert "AI 生成" in result.stdout or "疑似" in result.stdout
    assert "未启用" not in result.stdout

