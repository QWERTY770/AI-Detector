from __future__ import annotations

import json
import threading
import time

import pytest

from aidetector.engines import online as online_module
from aidetector.engines.online import ONLINE_RUNNERS
from aidetector.errors import EngineError, InputError
from aidetector.orchestrator import resolve_requested_engines, scan_image

from .conftest import FIXTURES

GENERATED = str(FIXTURES / "generated" / "flux2_pro.jpg")


def test_offline_report_contract_and_no_secret_fields(offline_report):
    report = offline_report
    assert report["schema_version"] == "1.0"
    assert report["tool"]["mode"] == "offline"
    assert report["tool"]["requested_engines"] == ["metadata", "smogy", "community_forensics"]
    assert report["partial"] is False
    assert report["assessment"]["ai_probability"] > 0.85
    assert report["assessment"]["confidence_id"] == "medium"
    by_id = {item["id"]: item for item in report["engines"]}
    assert by_id["metadata"]["status"] == "ok" and by_id["metadata"]["ai_probability"] is None
    assert by_id["smogy"]["status"] == "ok" and by_id["community_forensics"]["status"] == "ok"
    for remote in ("wasitai", "illuminarty", "isgenai", "hf_hussein", "hf_wiltodelta", "hf_arkiit", "screening", "light", "flagship"):
        assert by_id[remote]["status"] == "skipped"
        assert by_id[remote]["fusion"]["available"] is False
    assert report["privacy"]["remote_engines_succeeded"] == []
    assert "path" not in report["image"] and "data" not in report["image"]
    serialized = json.dumps(report, ensure_ascii=False)
    assert "key-deepseek" not in serialized and "key.txt" not in serialized
    assert "sk-" not in serialized.replace("sk-type", "").replace("risk-", "")
    assert report["assessment"]["method_note"]
    assert report["disclaimer"]


def test_unknown_mode_or_engine_is_an_input_error():
    with pytest.raises(InputError) as exc:
        resolve_requested_engines("turbo", None)
    assert exc.value.code == "bad_mode"
    with pytest.raises(InputError) as exc:
        resolve_requested_engines("offline", ["smogy", "not-a-real-engine"])
    assert exc.value.code == "unknown_engine"
    with pytest.raises(InputError) as exc:
        resolve_requested_engines("offline", [])
    assert exc.value.code == "no_engines"


def test_explicit_engine_list_is_ordered_and_deduplicated():
    requested, mode = resolve_requested_engines("offline", ["community_forensics", "smogy", "smogy"])
    assert requested == ["smogy", "community_forensics"]
    assert mode == "custom"


def test_invalid_image_raises_input_error(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(InputError) as exc:
        scan_image(str(bad), {}, mode="offline")
    assert exc.value.code == "unsupported_image"


def test_one_engine_failure_returns_partial_results_without_aborting(monkeypatch, settings):
    def timed_out(info, settings, proxy=None):
        raise EngineError("online_timeout", "模拟：WasItAI 在 1 秒内未响应")

    monkeypatch.setitem(ONLINE_RUNNERS, "wasitai", timed_out)
    report = scan_image(GENERATED, settings, engine_ids=["community_forensics", "wasitai"])
    by_id = {item["id"]: item for item in report["engines"]}
    assert report["partial"] is True
    assert report["assessment"]["partial"] is True
    assert report["assessment"]["failed_engines"] == 1
    assert report["assessment"]["ai_probability"] is not None
    assert by_id["community_forensics"]["status"] == "ok"
    assert by_id["wasitai"]["status"] == "error"
    assert by_id["wasitai"]["error"]["code"] == "online_timeout"
    assert by_id["wasitai"]["fusion"]["available"] is False
    # Explicit lists are normalised to canonical engine order.
    assert report["tool"]["requested_engines"] == ["community_forensics", "wasitai"]


def test_progress_events_report_each_finished_engine(monkeypatch, settings, offline_report):
    events = []
    # Reuse a tiny valid fixture and only local models, no network.
    report = scan_image(GENERATED, settings, mode="offline", progress=events.append)
    finished = [e for e in events if e["type"] == "engine_finished"]
    started = [e for e in events if e["type"] == "engine_started"]
    assert {e["engine"] for e in started} == {"metadata", "smogy", "community_forensics"}
    assert {e["engine"] for e in finished} == {"metadata", "smogy", "community_forensics"}
    assert [e["completed"] for e in finished] == [1, 2, 3]
    assert all(e["total"] == 3 for e in finished)


def test_streaming_snapshot_is_emitted_before_slow_llm_and_final_updates_it(monkeypatch, settings):
    import aidetector.orchestrator as orchestrator

    started = threading.Event()
    release = threading.Event()
    condition = threading.Condition()
    events = []
    result = {}

    def fake_local(engine_id, info, settings):
        return {
            "ai_probability": 0.97 if engine_id == "smogy" else 0.93,
            "score_type": "test", "summary": "模拟本地结果", "source": "test", "details": {},
        }

    def fake_slow_llm(engine_id, info, settings, proxy_override=None):
        started.set()
        release.wait(12)
        return {
            "ai_probability": 0.80,
            "score_type": "test", "summary": "模拟较慢的 Sol 结果", "source": "test", "details": {},
        }

    monkeypatch.setattr(orchestrator, "run_local_engine", fake_local)
    monkeypatch.setattr(orchestrator, "run_llm_engine", fake_slow_llm)

    def on_event(event):
        with condition:
            events.append(event)
            condition.notify_all()

    def run_scan():
        result["report"] = scan_image(
            GENERATED, settings, engine_ids=["smogy", "community_forensics", "light"], progress=on_event
        )

    thread = threading.Thread(target=run_scan, name="test-streaming-scan")
    thread.start()
    try:
        deadline = time.time() + 10
        with condition:
            while time.time() < deadline and not any(e["type"] == "partial_report" for e in events):
                condition.wait(0.05)
        partial_events = [e for e in events if e["type"] == "partial_report"]
        assert partial_events, f"no partial_report emitted; events={[e['type'] for e in events]}"
        assert started.is_set()
        snapshot = partial_events[-1]["report"]
        assert snapshot["provisional"] is True
        assert snapshot["partial"] is True
        assert snapshot["progress"] == {
            "completed": 2, "total": 3, "pending_engines": ["light"], "in_progress": True,
        }
        assert snapshot["assessment"]["in_progress"] is True
        assert snapshot["assessment"]["partial"] is True
        assert snapshot["assessment"]["pending_engines"] == 1
        assert snapshot["assessment"]["failed_engines"] == 0
        assert snapshot["assessment"]["informative_engines"] == 2
        assert snapshot["assessment"]["ai_probability"] > 0.85
        assert "检测仍在进行" in snapshot["assessment"]["summary"]
        snap_by_id = {e["id"]: e for e in snapshot["engines"]}
        assert snap_by_id["light"]["status"] == "pending"
        assert snap_by_id["light"]["fusion"]["limiting"] == "engine_pending"
        assert snap_by_id["smogy"]["status"] == "ok"
        assert snap_by_id["flagship"]["status"] == "skipped"
        early_probability = snapshot["assessment"]["ai_probability"]
        # The scan must still be blocked on the slow visual model at this point.
        assert thread.is_alive()
        release.set()
        thread.join(timeout=12)
        assert not thread.is_alive()
        final = result["report"]
        assert final["provisional"] is False
        assert final["partial"] is False
        assert final["progress"] == {"completed": 3, "total": 3, "pending_engines": [], "in_progress": False}
        assert final["assessment"]["in_progress"] is False
        assert final["assessment"]["pending_engines"] == 0
        assert final["assessment"]["informative_engines"] == 3
        assert final["assessment"]["ai_probability"] != early_probability
        final_by_id = {e["id"]: e for e in final["engines"]}
        assert final_by_id["light"]["status"] == "ok"
        assert final_by_id["light"]["ai_probability"] == 0.80
        assert "检测仍在进行" not in final["assessment"]["summary"]
    finally:
        release.set()
        if thread.is_alive():
            thread.join(timeout=5)
