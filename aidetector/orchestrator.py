"""Parallel scan orchestration, partial-failure handling and report assembly."""
from __future__ import annotations

import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Callable

from .aggregation import FUSION_NOTE, FUSION_VERSION, aggregate_results
from .config import (
    ENGINE_BY_ID,
    ENGINE_ORDER,
    GROUP_BASE_WEIGHTS,
    LOCAL_ENGINE_IDS,
    ONLINE_DETECTOR_IDS,
    PRESETS,
    PRESET_LABELS,
    REMOTE_ENGINE_IDS,
    VERSION,
    VISION_ENGINE_IDS,
    engine_metadata,
)
from .engines.llm import run_llm_engine
from .engines.local_models import run_local_engine
from .engines.online import run_online_engine
from .errors import AIDetectorError, InputError
from .imaging import ImageInfo, load_image_info
from .metadata import run_metadata_engine
from .net import mask_proxy, resolve_proxy

REMOTE_ENGINES = set(REMOTE_ENGINE_IDS)
LOCAL_ENGINES = set(LOCAL_ENGINE_IDS)


def resolve_requested_engines(mode: str = "balanced", engine_ids: list[str] | None = None) -> tuple[list[str], str]:
    if engine_ids is not None:
        cleaned: list[str] = []
        for item in engine_ids:
            engine_id = str(item).strip().lower()
            if not engine_id:
                continue
            if engine_id not in ENGINE_BY_ID:
                raise InputError("unknown_engine", f"未知引擎：{engine_id}。可选：{', '.join(ENGINE_ORDER)}")
            if engine_id not in cleaned:
                cleaned.append(engine_id)
        if not cleaned:
            raise InputError("no_engines", "至少需要一个检测引擎。")
        cleaned = [eid for eid in ENGINE_ORDER if eid in cleaned]
        return cleaned, "custom"
    if mode not in PRESETS:
        raise InputError("bad_mode", f"未知模式：{mode}。可选：{', '.join(PRESETS)}")
    return list(PRESETS[mode]), mode


def _engine_label(engine_id: str, settings: dict | None = None) -> str:
    return str(engine_metadata(engine_id, settings).get("name") or ENGINE_BY_ID[engine_id]["name"])


def _call_engine(engine_id: str, info: ImageInfo, settings: dict, proxy_override: str | None) -> dict:
    if engine_id == "metadata":
        return run_metadata_engine(info, settings)
    if engine_id in {"smogy", "community_forensics"}:
        return run_local_engine(engine_id, info, settings)
    if engine_id in ONLINE_DETECTOR_IDS:
        return run_online_engine(engine_id, info, settings, proxy_override)
    if engine_id in VISION_ENGINE_IDS:
        return run_llm_engine(engine_id, info, settings, proxy_override)
    raise AIDetectorError("unknown_engine", f"未知引擎：{engine_id}")


def _execute_engine(engine_id: str, info: ImageInfo, settings: dict, proxy_override: str | None) -> dict:
    meta = engine_metadata(engine_id, settings)
    started = time.perf_counter()
    try:
        payload = _call_engine(engine_id, info, settings, proxy_override)
        elapsed = (time.perf_counter() - started) * 1000
        network_ms = payload.pop("_network_ms", None)
        payload.pop("_engine_meta", None)
        probability = payload.pop("ai_probability", None)
        score_type = payload.pop("score_type", None)
        result: dict[str, Any] = {
            **meta,
            "status": "ok",
            "latency_ms": round(elapsed, 1),
            "ai_probability": probability,
            "score_type": score_type,
            "summary": payload.pop("summary", ""),
            "source": payload.pop("source", ""),
            "details": payload.pop("details", {}),
            "error": None,
        }
        if network_ms is not None:
            result["network_ms"] = network_ms
        return result
    except AIDetectorError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        return {
            **meta,
            "status": "error",
            "latency_ms": round(elapsed, 1),
            "ai_probability": None,
            "score_type": None,
            "summary": "该来源不可用，已跳过并继续其他检测。",
            "source": "",
            "details": {},
            "error": exc.as_dict(),
        }
    except Exception as exc:  # Isolate every optional provider from the rest of the scan.
        elapsed = (time.perf_counter() - started) * 1000
        return {
            **meta,
            "status": "error",
            "latency_ms": round(elapsed, 1),
            "ai_probability": None,
            "score_type": None,
            "summary": "该来源发生未预期错误，已跳过并继续其他检测。",
            "source": "",
            "details": {},
            "error": {"code": "unexpected_engine_error", "message": f"检测源内部错误：{type(exc).__name__}"},
        }


def _skipped_result(engine_id: str, settings: dict | None = None) -> dict:
    meta = engine_metadata(engine_id, settings)
    return {
        **meta,
        "status": "skipped",
        "latency_ms": 0.0,
        "ai_probability": None,
        "score_type": None,
        "summary": "当前模式未启用该来源。",
        "source": "",
        "details": {},
        "error": None,
    }


def _pending_result(engine_id: str, settings: dict | None = None) -> dict:
    meta = engine_metadata(engine_id, settings)
    return {
        **meta,
        "status": "pending",
        "latency_ms": None,
        "ai_probability": None,
        "score_type": None,
        "summary": "正在等待该来源返回；结果到达后会自动更新。",
        "source": "",
        "details": {},
        "error": None,
    }


def _assemble_report(
    info: ImageInfo,
    settings: dict,
    requested: list[str],
    resolved_mode: str,
    results: list[dict],
    *,
    started_dt: datetime,
    wall_start: float,
    proxy_override: str | None,
    provisional: bool = False,
) -> dict[str, Any]:
    """Build a complete or provisional (pending engines present) report."""
    assessment, groups = aggregate_results(results, requested)
    by_id = {item["id"]: item for item in results}
    metadata_result = by_id.get("metadata")
    metadata_payload = (
        metadata_result.get("details", {})
        if metadata_result and metadata_result.get("status") == "ok"
        else {"summary": "元数据检测尚未完成或未能完成。", "evidence": {"level": "none", "ai_probability": None, "group_multiplier": 0.0}, "signals": [], "fields": {}}
    )
    finished_dt = datetime.now().astimezone()
    duration_ms = round((time.perf_counter() - wall_start) * 1000, 1)
    proxy_used = resolve_proxy(settings, proxy_override) if any(eid in REMOTE_ENGINES for eid in requested) else None
    succeeded_ids = [eid for eid in requested if by_id[eid]["status"] == "ok"]
    pending_ids = [eid for eid in requested if by_id[eid]["status"] == "pending"]
    attempted_remote = [eid for eid in requested if eid in REMOTE_ENGINES]
    sent_remote = [eid for eid in succeeded_ids if eid in REMOTE_ENGINES]
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "tool": {
            "name": "AIDetector",
            "version": VERSION,
            "mode": resolved_mode,
            "mode_label": PRESET_LABELS.get(resolved_mode, "自定义"),
            "requested_engines": requested,
            "proxy": mask_proxy(proxy_used) if proxy_used else "未使用或直连",
        },
        "image": {
            "filename": info.filename,
            "sha256": info.sha256,
            "size_bytes": info.size_bytes,
            "width": info.width,
            "height": info.height,
            "format": info.format,
            "mode": info.mode,
            "frames": info.frames,
            "orientation_applied": info.orientation_applied,
        },
        "started_at": started_dt.isoformat(timespec="seconds"),
        "finished_at": finished_dt.isoformat(timespec="seconds"),
        "duration_ms": duration_ms,
        "provisional": bool(provisional),
        "partial": bool(assessment["partial"]),
        "progress": {
            "completed": len(requested) - len(pending_ids),
            "total": len(requested),
            "pending_engines": pending_ids,
            "in_progress": bool(pending_ids),
        },
        "assessment": assessment,
        "aggregation": {
            "version": FUSION_VERSION,
            "method_note": FUSION_NOTE,
            "base_group_weights": GROUP_BASE_WEIGHTS,
            "groups": groups,
        },
        "engines": results,
        "metadata": metadata_payload,
        "privacy": {
            "remote_engines_requested": attempted_remote,
            "remote_engines_succeeded": sent_remote,
            "local_only_engines": [eid for eid in requested if eid in LOCAL_ENGINES],
            "note": (
                "离线引擎和元数据解析在本机完成。在线检测器会收到图片文件（原格式或归一化 JPEG）；"
                "视觉 API 会收到最长边 896 px 的 JPEG 及固定取证提示词。API Key 不会被发送给在线检测器。"
            ),
        },
        "disclaimer": (
            "本报告是辅助筛查，不是来源鉴定或法律结论。检测器可能误判，尤其是经过压缩、裁切、局部重绘、"
            "风格迁移或对抗性处理的图片。不要把单一百分比当作事实认证。"
        ),
    }
    return report


def _provisional_report(
    info: ImageInfo,
    settings: dict,
    requested: list[str],
    resolved_mode: str,
    completed: dict[str, dict],
    *,
    started_dt: datetime,
    wall_start: float,
    proxy_override: str | None,
) -> tuple[dict[str, Any], list[str]]:
    """Freeze completed results and add pending placeholders for a UI snapshot."""
    requested_set = set(requested)
    snapshot: list[dict] = []
    pending_ids: list[str] = []
    for engine_id in ENGINE_ORDER:
        if engine_id not in requested_set:
            snapshot.append(_skipped_result(engine_id, settings))
        elif engine_id in completed:
            snapshot.append(copy.deepcopy(completed[engine_id]))
        else:
            snapshot.append(_pending_result(engine_id, settings))
            pending_ids.append(engine_id)
    report = _assemble_report(
        info, settings, requested, resolved_mode, snapshot,
        started_dt=started_dt, wall_start=wall_start, proxy_override=proxy_override,
        provisional=bool(pending_ids),
    )
    return report, pending_ids


def scan_image(
    source: str,
    settings: dict,
    *,
    mode: str = "balanced",
    engine_ids: list[str] | None = None,
    proxy_override: str | None = None,
    progress: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Analyse one local image. Optional provider failures never abort the scan."""
    requested, resolved_mode = resolve_requested_engines(mode, engine_ids)
    info = load_image_info(source)
    started_dt = datetime.now().astimezone()
    wall_start = time.perf_counter()
    results_by_id: dict[str, dict] = {}
    for engine_id in ENGINE_ORDER:
        if engine_id not in requested:
            results_by_id[engine_id] = _skipped_result(engine_id, settings)

    event_lock = threading.Lock()
    progress_count = 0

    def emit(event: dict) -> None:
        if progress is None:
            return
        with event_lock:
            try:
                progress(event)
            except Exception:
                pass

    for engine_id in requested:
        emit({"type": "engine_started", "engine": engine_id, "name": _engine_label(engine_id, settings)})
    local_requested = [eid for eid in requested if eid in LOCAL_ENGINES]
    stream_enabled = any(eid in REMOTE_ENGINES for eid in requested)
    try:
        with ThreadPoolExecutor(max_workers=min(12, len(requested)), thread_name_prefix="aidetect") as pool:
            futures = {
                pool.submit(_execute_engine, engine_id, info, settings, proxy_override): engine_id
                for engine_id in requested
            }
            for future in as_completed(futures):
                engine_id = futures[future]
                result = future.result()
                results_by_id[engine_id] = result
                progress_count += 1
                emit({
                    "type": "engine_finished",
                    "engine": engine_id,
                    "name": _engine_label(engine_id, settings),
                    "status": result["status"],
                    "ai_probability": result.get("ai_probability"),
                    "latency_ms": result.get("latency_ms"),
                    "completed": progress_count,
                    "total": len(requested),
                    "error": result.get("error"),
                })
                pending_ids = [eid for eid in requested if eid not in results_by_id]
                offline_ready = all(eid in results_by_id for eid in local_requested)
                if stream_enabled and pending_ids and offline_ready:
                    snapshot, pending_ids = _provisional_report(
                        info, settings, requested, resolved_mode, results_by_id,
                        started_dt=started_dt, wall_start=wall_start, proxy_override=proxy_override,
                    )
                    if snapshot["assessment"]["informative_engines"] > 0:
                        emit({
                            "type": "partial_report",
                            "report": snapshot,
                            "completed": progress_count,
                            "total": len(requested),
                            "pending_engines": pending_ids,
                        })
    except Exception as exc:
        # A defensive fallback for failures outside an engine's own isolation.
        for engine_id in requested:
            if engine_id not in results_by_id:
                results_by_id[engine_id] = {
                    **_skipped_result(engine_id, settings),
                    "status": "error",
                    "summary": "调度器未能完成该来源。",
                    "error": {"code": "orchestration_error", "message": type(exc).__name__},
                }

    results = [results_by_id[engine_id] for engine_id in ENGINE_ORDER]
    return _assemble_report(
        info, settings, requested, resolved_mode, results,
        started_dt=started_dt, wall_start=wall_start, proxy_override=proxy_override,
        provisional=False,
    )


def default_report_paths(source: str, settings: dict, timestamp: datetime | None = None) -> tuple:
    from pathlib import Path

    from .config import APP_ROOT

    stem = Path(source).stem or "image"
    safe_stem = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in stem)[:60] or "image"
    stamp = (timestamp or datetime.now()).strftime("%Y%m%d-%H%M%S")
    reports_dir = Path(settings.get("reports_dir", "reports"))
    if not reports_dir.is_absolute():
        reports_dir = APP_ROOT / reports_dir
    reports_dir.mkdir(parents=True, exist_ok=True)
    base = reports_dir / f"{safe_stem}-{stamp}"
    return base.with_suffix(".json"), base.with_suffix(".html")
