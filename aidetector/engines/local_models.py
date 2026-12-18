"""Two local ONNX image detectors; no network access is involved."""
from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image

from ..config import ENGINE_BY_ID, project_path
from ..errors import ConfigError, EngineError
from ..imaging import ImageInfo, load_rgb

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

SMOGY_SOURCE = "https://huggingface.co/onnx-community/SMOGY-Ai-images-detector-ONNX"
COMMUNITY_SOURCE = "https://huggingface.co/Thermostatic/community-forensics-low-quality-detector-2026-08"


@dataclass
class Runtime:
    session: ort.InferenceSession
    input_name: str
    load_ms: float
    threads: int
    lock: threading.Lock = field(default_factory=threading.Lock)


_CACHE: dict[tuple[str, int], Runtime] = {}
_CACHE_LOCK = threading.Lock()


def _session_options(threads: int) -> ort.SessionOptions:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.log_severity_level = 3
    return options


def _get_runtime(model_id: str, settings: dict) -> Runtime:
    cfg = settings.get("models", {}).get(model_id, {})
    directory = project_path(settings, cfg.get("dir", f"models/{model_id}"))
    path = directory / cfg.get("file", "model.onnx")
    threads = max(1, min(int(cfg.get("onnx_threads", 4)), 8))
    key = (str(path.resolve()), threads)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            return cached
        if not path.exists():
            raise EngineError(
                "model_missing",
                f"缺少本地模型文件 {path.name}。运行 python -m aidetector install-models 可重新下载。",
            )
        started = time.perf_counter()
        try:
            session = ort.InferenceSession(
                str(path), sess_options=_session_options(threads), providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise EngineError("model_load_failed", f"本地模型 {model_id} 加载失败。", detail=str(exc)[:300]) from exc
        load_ms = (time.perf_counter() - started) * 1000
        runtime = Runtime(
            session=session, input_name=session.get_inputs()[0].name, load_ms=load_ms, threads=threads
        )
        _CACHE[key] = runtime
        return runtime


def clear_runtime_cache() -> None:
    """Release cached sessions (used by tests and clean shutdown)."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ConfigError("bad_model_config", f"模型配置文件无法读取：{path.name}", detail=str(exc)) from exc


def _model_paths(model_id: str, settings: dict) -> tuple[Path, Path]:
    cfg = settings.get("models", {}).get(model_id, {})
    directory = project_path(settings, cfg.get("dir", f"models/{model_id}"))
    return directory, directory / cfg.get("file", "model.onnx")


def _array_to_nchw(image: Image.Image) -> np.ndarray:
    array = np.asarray(image, dtype=np.float32) / np.float32(255.0)
    array = (array - IMAGENET_MEAN) / IMAGENET_STD
    return np.ascontiguousarray(array.transpose(2, 0, 1)[None, ...], dtype=np.float32)


def _smogy_input(image: Image.Image) -> np.ndarray:
    # The ONNX-community card uses the ViTFeatureExtractor-style direct 224×224 resize.
    resized = image.resize((224, 224), Image.Resampling.BICUBIC)
    try:
        return _array_to_nchw(resized)
    finally:
        resized.close()


def _community_input(image: Image.Image) -> np.ndarray:
    # Follows config.json/README: shortest edge → 440 px, center crop 384×384, ImageNet normalisation.
    width, height = image.size
    scale = 440.0 / min(width, height)
    resized_size = (max(384, round(width * scale)), max(384, round(height * scale)))
    resized = image.resize(resized_size, Image.Resampling.BICUBIC)
    try:
        left = max(0, (resized.width - 384) // 2)
        top = max(0, (resized.height - 384) // 2)
        crop = resized.crop((left, top, left + 384, top + 384))
        try:
            return _array_to_nchw(crop)
        finally:
            crop.close()
    finally:
        resized.close()


def _softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - np.max(values)
    exp = np.exp(shifted)
    return exp / np.sum(exp)


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-min(value, 60.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(value, -60.0))
    return z / (1.0 + z)


def run_smogy(info: ImageInfo, settings: dict) -> dict:
    directory, model_path = _model_paths("smogy", settings)
    runtime = _get_runtime("smogy", settings)
    config = _read_json(directory / "config.json")
    labels = {int(k): str(v) for k, v in config.get("id2label", {"0": "artificial", "1": "human"}).items()}
    image = load_rgb(info)
    try:
        tensor = _smogy_input(image)
    finally:
        image.close()
    started = time.perf_counter()
    with runtime.lock:
        logits = np.asarray(runtime.session.run(None, {runtime.input_name: tensor})[0], dtype=np.float64)[0]
    infer_ms = (time.perf_counter() - started) * 1000
    probabilities = _softmax(logits.reshape(-1))
    label_scores = {labels.get(i, str(i)): float(probabilities[i]) for i in range(len(probabilities))}
    ai_index = next((i for i, label in labels.items() if label.lower() in {"artificial", "ai", "ai_generated", "fake"}), 0)
    ai_probability = float(probabilities[ai_index])
    predicted = labels.get(int(np.argmax(logits)), str(np.argmax(logits)))
    return {
        "ai_probability": ai_probability,
        "score_type": "model_softmax_probability",
        "summary": f"SMOGY 判定「{predicted}」，AI 概率 {ai_probability * 100:.1f}%（未校准 softmax）。",
        "source": SMOGY_SOURCE,
        "details": {
            "local_model": "onnx-community/SMOGY-Ai-images-detector-ONNX",
            "license": "CC-BY-NC-4.0（仅限非商业用途）",
            "logits": [float(v) for v in logits],
            "label_scores": label_scores,
            "predicted_label": predicted,
            "preprocessing": "EXIF 旋转 → RGB → 双三次直接缩放 224×224 → ImageNet 归一化",
            "load_ms": round(runtime.load_ms, 1),
            "inference_ms": round(infer_ms, 1),
        },
    }


def run_community_forensics(info: ImageInfo, settings: dict) -> dict:
    directory, _ = _model_paths("community_forensics", settings)
    runtime = _get_runtime("community_forensics", settings)
    config = _read_json(directory / "config.json")
    calibration = config.get("calibration", {})
    slope = float(calibration.get("slope", 0.6352260751077209))
    intercept = float(calibration.get("intercept", -0.2643220522904507))
    threshold = float(config.get("target_probability_threshold", 0.65))
    image = load_rgb(info)
    try:
        tensor = _community_input(image)
    finally:
        image.close()
    started = time.perf_counter()
    with runtime.lock:
        output = np.asarray(runtime.session.run(None, {runtime.input_name: tensor})[0], dtype=np.float64)
    infer_ms = (time.perf_counter() - started) * 1000
    raw_logit = float(output.reshape(-1)[0])
    probability = _sigmoid(slope * raw_logit + intercept)
    above = probability >= threshold
    return {
        "ai_probability": probability,
        "score_type": "model_platt_probability",
        "summary": (
            f"Community Forensics 校准概率 {probability * 100:.1f}%，"
            f"{'高于' if above else '低于'}作者阈值 {threshold:.2f}。"
        ),
        "source": COMMUNITY_SOURCE,
        "details": {
            "local_model": "Thermostatic/community-forensics-low-quality-detector-2026-08",
            "license": "MIT（社区微调，非 OwensLab 官方发布）",
            "raw_logit": raw_logit,
            "platt_slope": slope,
            "platt_intercept": intercept,
            "decision_threshold": threshold,
            "above_threshold": above,
            "preprocessing": "EXIF 旋转 → RGB → 短边双三次缩放至 440 → 中心裁剪 384×384 → ImageNet 归一化",
            "load_ms": round(runtime.load_ms, 1),
            "inference_ms": round(infer_ms, 1),
        },
    }


LOCAL_RUNNERS = {
    "smogy": run_smogy,
    "community_forensics": run_community_forensics,
}


def run_local_engine(engine_id: str, info: ImageInfo, settings: dict) -> dict:
    if engine_id not in LOCAL_RUNNERS:
        raise EngineError("unknown_engine", f"未知的本地引擎：{engine_id}")
    try:
        payload = LOCAL_RUNNERS[engine_id](info, settings)
    except (EngineError, ConfigError):
        raise
    except Exception as exc:
        raise EngineError("inference_failed", f"本地模型 {engine_id} 推理失败。", detail=str(exc)[:300]) from exc
    payload["_engine_meta"] = dict(ENGINE_BY_ID[engine_id])
    return payload

