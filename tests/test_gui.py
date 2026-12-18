from __future__ import annotations

import time
import json
import threading

# Import the GUI before creating QApplication in the session fixture; this also
# loads onnxruntime before Qt (a Windows offscreen stability requirement).
from aidetector import gui as gui_module
from aidetector.config import ENGINE_ORDER, PRESETS

from .conftest import FIXTURES


def _pump(app, duration=0.08):
    end = time.time() + duration
    while time.time() < end:
        app.processEvents()
        time.sleep(0.015)


def test_gui_idle_presets_and_custom_count(qapp):
    window = gui_module.create_main_window(show=False)
    try:
        assert window.stack.currentIndex() == 0
        assert window.selected_preset == "balanced"
        assert window.preset_buttons["balanced"].isChecked()
        window.preset_buttons["deep"].click()
        assert window.selected_preset == "deep"
        assert window.engine_ids == PRESETS["deep"]
        assert window.selected_count.text().startswith(f"{len(PRESETS['deep'])} / {len(ENGINE_ORDER)}")
        window.preset_buttons["offline"].click()
        assert window.selected_preset == "offline"
        assert window.engine_ids == PRESETS["offline"]
        assert window.selected_count.text().startswith(f"{len(PRESETS['offline'])} / {len(ENGINE_ORDER)}")
        assert window.analyze_button.isEnabled()
        assert not window.export_button.isEnabled()
    finally:
        window.close()
        _pump(qapp)


def test_gui_load_image_and_threaded_offline_flow(qapp):
    window = gui_module.create_main_window(show=True)
    try:
        assert window.load_image(str(FIXTURES / "generated" / "flux2_pro.jpg")) is True
        assert window.current_image.endswith("flux2_pro.jpg")
        assert window.preview_label.pixmap() is not None and not window.preview_label.pixmap().isNull()
        assert window.drop_placeholder.isHidden()
        window.preset_buttons["offline"].click()
        window.analyze_button.click()
        assert window.worker is not None
        assert not window.analyze_button.isEnabled()
        assert window.analyze_button.text().startswith("正在并行")
        deadline = time.time() + 45
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
            if window.current_report is not None and window.worker is None:
                break
        _pump(qapp, 0.15)
        assert window.current_report is not None, window.status_label.text()
        report = window.current_report
        assert report["tool"]["mode"] == "offline"
        assert report["assessment"]["ai_probability"] > 0.85
        assert window.stack.currentIndex() == 1
        assert window._state == "complete"
        assert window.export_button.isEnabled()
        assert "高度疑似 AI 生成" in window.verdict_label.text()
        assert "证据方向较一致" in window.conf_chip.text()
        assert window.engine_list.count() == 3
        assert window.worker is None
        assert window.progress_bar.isHidden()
        assert window.run_meta.text().startswith("离线")
    finally:
        deadline = time.time() + 40
        while window.worker is not None and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        window.close()
        _pump(qapp)


def test_gui_new_image_resets_previous_report(qapp):
    window = gui_module.create_main_window(show=False)
    try:
        assert window.load_image(str(FIXTURES / "generated" / "flux2_pro.jpg"))
        # Build a minimal-looking stale report through the normal render path
        # would require a scan; instead verify the reset logic using state.
        window.current_report = {"stale": True}
        window.stack.setCurrentIndex(1)
        window.export_button.setEnabled(True)
        assert window.load_image(str(FIXTURES / "real" / "portrait.jpg"))
        assert window.current_report is None
        assert window.stack.currentIndex() == 0
        assert not window.export_button.isEnabled()
        assert window.file_meta.text().startswith("900 × 650") or "JPG" in window.file_meta.text()
    finally:
        window.close()
        _pump(qapp)


def test_gui_export_uses_json_and_html_siblings(qapp, offline_report, monkeypatch, tmp_path):
    from PyQt5.QtWidgets import QFileDialog, QMessageBox

    window = gui_module.create_main_window(show=False)
    try:
        assert window.load_image(str(FIXTURES / "generated" / "flux2_pro.jpg"))
        window.current_report = offline_report
        window.export_button.setEnabled(True)
        # Typing an .html name must not cause JSON to overwrite the HTML target.
        target = tmp_path / "export-demo.html"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *args, **kwargs: (str(target), "")))
        monkeypatch.setattr(QMessageBox, "exec_", lambda self: 0)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: None)
        window._export_report()
        json_file = tmp_path / "export-demo.json"
        html_file = tmp_path / "export-demo.html"
        assert json_file.exists() and html_file.exists()
        assert json.loads(json_file.read_text(encoding="utf-8"))["assessment"]["verdict_id"] == "high_ai"
        html_text = html_file.read_text(encoding="utf-8")
        assert html_text.startswith("<!doctype html>") and "导出" not in html_text[:30]
    finally:
        window.close()
        _pump(qapp)


def test_gui_shows_offline_partial_result_then_refreshes_when_llm_finishes(qapp, offline_report, monkeypatch):
    import aidetector.orchestrator as orchestrator

    release = threading.Event()
    entered = threading.Event()

    def fake_slow_llm(engine_id, info, settings, proxy_override=None):
        entered.set()
        assert release.wait(25)
        return {
            "ai_probability": 0.30,
            "score_type": "test",
            "summary": "模拟较慢视觉模型返回的 30% 结果",
            "source": "test",
            "details": {},
        }

    monkeypatch.setattr(orchestrator, "run_llm_engine", fake_slow_llm)
    window = gui_module.create_main_window(show=True)
    try:
        assert window.load_image(str(FIXTURES / "generated" / "flux2_pro.jpg"))
        # A custom stream-enabled set: two real local engines plus one slow fake LLM.
        # This exercises the exact progressive UI path without any network calls.
        window.selected_preset = "custom"
        window.engine_ids = ["smogy", "community_forensics", "light"]
        window._update_selected_count()
        window.analyze_button.click()
        deadline = time.time() + 25
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.025)
            if window.current_report is not None and window.current_report.get("provisional"):
                break
        _pump(qapp, 0.08)
        assert entered.is_set()
        assert window._state == "running"
        assert window.worker is not None and window.worker.isRunning()
        partial = window.current_report
        assert partial is not None and partial["provisional"] is True
        assert partial["progress"]["completed"] == 2 and partial["progress"]["pending_engines"] == ["light"]
        assert window.stack.currentIndex() == 1
        assert not window.analyze_button.isEnabled()
        assert not window.export_button.isEnabled()
        assert window.progress_bar.isHidden() is False
        assert window.progress_bar.value() == 2
        assert "阶段性结果" in window.run_meta.text() and "2/3" in window.run_meta.text()
        assert "阶段结果" in window.partial_chip.text() and window.partial_chip.isHidden() is False
        early_percent = partial["assessment"]["percent"]
        assert window.score_dial._probability == partial["assessment"]["ai_probability"]
        assert window.score_dial._probability > 0.85
        from PyQt5.QtWidgets import QLabel

        pending_card = window.engine_list.itemAt(2).widget()
        pending_text = "\n".join(label.text() for label in pending_card.findChildren(QLabel))
        assert "等待中" in pending_text and "尚未计入综合评分" in pending_text
        release.set()
        deadline = time.time() + 30
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.025)
            if window.current_report is not None and window._state == "complete" and window.worker is None:
                break
        _pump(qapp, 0.12)
        final = window.current_report
        assert final is not None and final["provisional"] is False
        assert final["progress"]["completed"] == 3 and final["progress"]["in_progress"] is False
        assert window._state == "complete"
        assert window.worker is None
        assert window.export_button.isEnabled()
        assert window.progress_bar.isHidden() is True
        assert window.engine_list.count() == 3
        assert final["assessment"]["percent"] != early_percent
        assert window.score_dial._probability == final["assessment"]["ai_probability"]
        assert "阶段性结果" not in window.run_meta.text()
        assert window.partial_chip.isHidden() is True
        assert "检测完成" in window.status_label.text()
    finally:
        release.set()
        deadline = time.time() + 30
        while window.worker is not None and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        window.close()
        _pump(qapp)
