from __future__ import annotations

import copy
import json
import re

from aidetector.reporting import (
    format_terminal_summary,
    render_html_report,
    save_report,
)
from aidetector.config import ENGINE_ORDER

from .conftest import FIXTURES, ROOT


def test_html_report_is_self_contained_and_escapes_model_text(offline_report):
    report = copy.deepcopy(offline_report)
    report["assessment"]["summary"] = '<script>alert("x")</script> 恶意文本'
    report["engines"][1]["summary"] = "<img src=x onerror=alert(1)>"
    html = render_html_report(report, image_path=str(FIXTURES / "generated" / "flux2_pro.jpg"))
    assert html.startswith("<!doctype html>")
    assert "<script" not in html.lower()
    assert "<img src=x" not in html
    assert "&lt;script&gt;" in html and "&lt;img src=x" in html
    assert "data:image/jpeg;base64," in html
    assert "http://" not in re.sub(r"data:[^'\"]+", "", html).split("<style>")[0]  # no external refs in head
    assert html.count("class='engine ") == len(ENGINE_ORDER)
    assert html.count("class='engine skipped'") == len(ENGINE_ORDER) - 3
    assert "高度疑似 AI 生成" in html


def test_save_report_writes_json_and_html(tmp_path, offline_report):
    json_path = tmp_path / "report.json"
    html_path = tmp_path / "report.html"
    saved_json, saved_html = save_report(
        offline_report, json_path, html_path=html_path, image_path=str(FIXTURES / "generated" / "flux2_pro.jpg")
    )
    assert saved_json == json_path and saved_html == html_path
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["assessment"]["verdict_id"] == "high_ai"
    assert "<html" in html_path.read_text(encoding="utf-8").lower()
    # JSON is strict (no NaN/Infinity) and newline terminated.
    text = json_path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def test_terminal_summary_handles_partial_failures(offline_report):
    report = copy.deepcopy(offline_report)
    wasitai = next(e for e in report["engines"] if e["id"] == "wasitai")
    wasitai.update({
        "status": "error", "ai_probability": None,
        "error": {"code": "online_timeout", "message": "模拟超时，已跳过该来源。"},
        "latency_ms": 1200.0, "fusion": {"available": False, "limiting": "engine_failed"},
    })
    report["assessment"]["partial"] = True
    report["assessment"]["failed_engines"] = 1
    text = format_terminal_summary(report, color=False, verbose=True)
    assert "高度疑似 AI 生成" in text
    assert "模拟超时" in text
    assert "未启用" in text
    assert "不可用" in text
    assert "\x1b[" not in text
